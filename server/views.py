# json преобразует текст JSON в объекты Python. uuid разбирает уникальные
# идентификаторы заказов и ключи повторных запросов.
import json
import uuid
from functools import wraps

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

# Точка в .models означает импорт из соседнего файла models.py пакета server.
from .models import CartItem, Order

# Функция возвращает класс пользователя, настроенный в Django. Через User.objects код
# обращается к его таблице.
User = get_user_model()
# Каталог и цены загружаются из products.json по коду товара.
# Оператор / у Path соединяет части пути. read_text() читает файл, json.loads
# превращает текст в список. Выражение {ключ: значение for ...} строит словарь.
# Например, PRODUCTS["volt"]["price"] даёт цену гитары. variants содержит варианты
# выбора, specs — характеристики.
PRODUCTS = {p["id"]: p for p in json.loads((settings.BASE_DIR / "server/products.json").read_text())}


# Ошибка проверки содержит сообщение и HTTP-статус для ответа.
class Invalid(Exception):
    # __init__ получает созданный объект self. Значение 400 используется, когда
    # вызывающий код опустил status. super() передаёт сообщение базовому Exception, а
    # self.status хранит код ответа.
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def error(message, status):
    # Слева в status=status — имя аргумента JsonResponse, справа — значение переменной.
    # Словарь в первом аргументе превращается в тело ответа.
    return JsonResponse({"error": message}, status=status)


# Django вызывает эту функцию при ошибке проверки CSRF. Параметр reason предусмотрен
# интерфейсом Django, клиент получает общее сообщение.
def csrf_failure(request, reason=""):
    return error("Сессия изменилась. Обновите страницу.", 403)


# Общая проверка метода запроса и доступа к закрытым адресам API.
# Звёздочка собирает позиционные аргументы в кортеж methods. В @endpoint("GET", "POST",
# private=True) он равен ("GET", "POST"). Параметр private после *methods задаётся по
# имени.
def endpoint(*methods, private=False):
    """Check the logged-in session before handing a request to a shop operation."""
    # endpoint возвращает декоратор decorate. При загрузке модуля decorate получает
    # исходную функцию fn и заменяет её функцией wrapped. Вложенная функция помнит
    # methods, private и fn.
    def decorate(fn):
        # Декораторы применяются снизу вверх. wraps сохраняет имя и описание fn,
        # require_http_methods отклоняет неподходящий метод с кодом 405, never_cache
        # запрещает кэширование ответа.
        @never_cache
        @require_http_methods(methods)
        @wraps(fn)
        # **kwargs собирает именованные параметры маршрута в словарь. Например, здесь
        # может оказаться order_id из адреса квитанции.
        def wrapped(request, **kwargs):
            # and проверяет оба условия, not меняет логическое значение. Ранний return
            # завершает обработку до вызова закрытой функции.
            if private and not request.user.is_authenticated:
                return error("Войдите в аккаунт.", 401)
            if private and request.method == "POST":
                # Заголовок приходит строкой, поэтому приводим номер аккаунта к str.
                # Оператор != проверяет различие. Это защищает от отправки данных из
                # вкладки прежнего пользователя.
                if request.headers.get("X-Shop-User") != str(request.user.pk):
                    return error("Аккаунт изменился. Обновите страницу.", 409)
            try:
                # При вызове **kwargs раскрывает словарь обратно в именованные
                # аргументы. Если fn вызовет raise Invalid(...), блок except получит
                # ошибку под именем exc.
                return fn(request, **kwargs)
            except Invalid as exc:
                return error(str(exc), exc.status)
        # Возвращаем саму функцию без скобок. Django вызовет её позже при запросе.
        return wrapped
    return decorate


# Читаем JSON из тела запроса и проверяем его формат.
def body(request):
    # Для API ожидаем JSON. При другом формате raise прерывает выполнение, а декоратор
    # формирует ответ 415.
    if request.content_type != "application/json":
        raise Invalid("Ожидается запрос JSON.", 415)
    try:
        # request.body содержит байты запроса. loads разбирает их, а except с кортежем
        # типов обрабатывает ошибки формата и кодировки.
        data = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        raise Invalid("Не удалось прочитать JSON.")
    # Корневой объект должен быть словарём, чтобы дальше читать именованные поля через
    # get().
    if not isinstance(data, dict):
        raise Invalid("Ожидается объект JSON.")
    return data


# Проверяем обязательное текстовое поле и убираем пробелы по краям.
def field(data, key, limit):
    # get возвращает None при отсутствии ключа. Условия с or проверяются слева направо
    # до первого истинного. Поэтому strip() вызывается только у строки.
    value = data.get(key)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise Invalid("Проверьте поля формы.")
    return value.strip()


# Проверяем формат почты и приводим адрес к нижнему регистру.
def email_field(data, limit=150):
    # Сначала field проверяет длину и убирает пробелы, затем lower() переводит адрес в
    # нижний регистр. validate_email проверяет формат.
    email = field(data, "email", limit).lower()
    try:
        validate_email(email)
    except ValidationError:
        raise Invalid("Введите корректный email.")
    return email


# Выбираем только позиции корзины текущего покупателя.
def cart_rows(user):
    # Генератор списка создаёт по словарю на каждую строку. В filter(user=user) слева
    # имя поля модели, справа объект покупателя. order_by("pk") задаёт стабильный
    # порядок для сравнения корзин.
    return [{"id": line.product_id, "variant": line.variant, "qty": line.qty}
            for line in CartItem.objects.filter(user=user).order_by("pk")]


# Гость получает пустую корзину, вошедший пользователь — свою.
def session_data(request):
    # Токен нужен клиенту для POST. Для гостя None превратится в JSON-значение null, а
    # [] обозначает пустой список.
    token = get_token(request)
    if not request.user.is_authenticated:
        return {"user": None, "cart": [], "csrf": token}
    user = request.user
    return {"user": {"id": user.pk, "email": user.email, "name": user.first_name},
            "cart": cart_rows(user), "csrf": token}


@endpoint("GET")
def session(request):
    # Сначала session_data формирует словарь, затем JsonResponse кодирует его в JSON и
    # возвращает браузеру.
    return JsonResponse(session_data(request))


@endpoint("POST")
def account(request, action):
    # body(request) вычисляется до вызова authenticate_account. После успеха выражение
    # A if условие else B выбирает 201 для регистрации и 200 для входа.
    authenticate_account(request, action, body(request))
    return JsonResponse(session_data(request), status=201 if action == "register" else 200)


# При регистрации создаём аккаунт, при входе проверяем пароль.
def authenticate_account(request, action, data):
    email = email_field(data)
    password = data.get("password")
    # Цепочка 1 <= len(password) <= 128 одновременно задаёт нижнюю и верхнюю границы.
    # При создании аккаунта ниже действует более строгий минимум в 8 символов.
    if not isinstance(password, str) or not 1 <= len(password) <= 128:
        raise Invalid("Пароль должен содержать от 1 до 128 символов.")
    if action == "register":
        name = field(data, "name", 100)
        if len(password) < 8:
            raise Invalid("Для регистрации нужен пароль от 8 символов.")
        try:
            with transaction.atomic():
                # create_user сохраняет хеш пароля. Email используется и как логин.
                # Если уникальный логин занят, база вызовет IntegrityError и блок
                # atomic откатит запись.
                user = User.objects.create_user(username=email, email=email, password=password, first_name=name)
        except IntegrityError:
            raise Invalid("Этот email уже зарегистрирован.", 409)
    else:
        # authenticate проверяет пароль. При неудаче результат равен None. Конструкция
        # is None проверяет именно отсутствие объекта пользователя.
        user = authenticate(request, username=email, password=password)
        if user is None:
            raise Invalid("Неверный email или пароль.", 401)
    # Связываем успешный вход с сессией браузера.
    login(request, user)


@endpoint("POST", private=True)
def sign_out(request):
    # После завершения сессии session_data покажет гостя. Позиции корзины остаются
    # привязаны к аккаунту в базе.
    logout(request)
    return JsonResponse(session_data(request))


# Проверяем, что выбранный вариант есть у этого товара.
def product_variant(data):
    # Распаковка присваивает два значения двум переменным. Условное выражение ниже ищет
    # товар только для строкового кода.
    product_id, variant = data.get("id"), data.get("variant")
    product = PRODUCTS.get(product_id) if isinstance(product_id, str) else None
    # Если товар не найден, or пропускает вторую проверку. Для найденного товара not in
    # проверяет отсутствие варианта в списке.
    if not product or variant not in product["variants"]:
        raise Invalid("Такого товара или варианта нет в каталоге.")
    return product


@endpoint("POST", private=True)
def change_cart(request):
    # Владельца берём из сессии Django. Тело запроса задаёт товар и изменение
    # количества. После записи заново читаем корзину.
    adjust_cart(request.user, body(request))
    return JsonResponse({"cart": cart_rows(request.user)})


# В одной транзакции изменяем количество или удаляем позицию.
@transaction.atomic
def adjust_cart(user, data):
    product = product_variant(data)
    delta = data.get("delta")
    # type проверяет точный тип, поэтому True не считается единицей. abs берёт модуль
    # числа для проверки диапазона. Исходный знак сохраняется для сложения.
    if type(delta) is not int or not 1 <= abs(delta) <= 99:
        raise Invalid("Некорректное изменение количества.")
    # dict(...) создаёт словарь условий. **key раскрывает их в filter как user=...,
    # product_id=..., variant=.... first() возвращает первую позицию или None.
    key = dict(user=user, product_id=product["id"], variant=data["variant"])
    line = CartItem.objects.filter(**key).first()
    # Если строка существует, начинаем с её количества, иначе с нуля. Добавляем delta,
    # затем min ограничивает результат сверху числом 99.
    qty = min(99, (line.qty if line else 0) + delta)
    if qty > 0:
        # По **key ищем позицию. defaults задаёт поля для обновления или создания. Если
        # количество стало нулевым или отрицательным, elif ниже удаляет существующую
        # позицию.
        CartItem.objects.update_or_create(**key, defaults={"qty": qty})
    elif line:
        line.delete()


# Пересчитываем сумму по ценам каталога с учётом доставки.
def order_data(data):
    method = data.get("method")
    # Скобки с двумя строками образуют кортеж разрешённых способов получения.
    if method not in ("pickup", "courier"):
        raise Invalid("Выберите способ получения.")
    rows = data.get("items")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 50:
        raise Invalid("Проверьте состав заказа.")
    items = []
    # На каждой итерации row содержит одну позицию. append добавляет проверенную копию
    # с ценой из каталога в новый список items.
    for row in rows:
        if not isinstance(row, dict):
            raise Invalid("Некорректная позиция корзины.")
        product = product_variant(row)
        qty = row.get("qty")
        if type(qty) is not int or not 1 <= qty <= 99:
            raise Invalid("Некорректное количество.")
        items.append(dict(id=product["id"], variant=row["variant"], qty=qty, price=product["price"]))
    # Для самовывоза адрес пустой. В sum(...) выражение с for по очереди передаёт
    # стоимость каждой позиции. Курьер добавляет 500 рублей к общей сумме один раз.
    return dict(name=field(data, "name", 100), email=email_field(data, 200), method=method,
                address=field(data, "address", 300) if method == "courier" else "",
                items=items, total=sum(i["qty"] * i["price"] for i in items) + (500 if method == "courier" else 0))


# Для квитанции выбираем номер, статус, позиции, сумму и способ получения.
def receipt(order):
    # Точка читает атрибут модели, а квадратные скобки выбирают ключ из словаря
    # payload. В ответ попадают только перечисленные поля.
    return dict(id=order.pk, status=order.status, total=order.payload["total"],
                method=order.payload["method"], items=order.payload["items"])


@endpoint("GET", "POST", private=True)
def orders(request):
    if request.method == "GET":
        # Знак минус в строке "-created_at" выбирает сортировку по убыванию даты.
        # return завершает ветку GET, оставшаяся часть функции обслуживает POST.
        mine = Order.objects.filter(user=request.user).order_by("-created_at")
        return JsonResponse({"orders": [receipt(order) for order in mine]})
    try:
        # get берёт ключ из HTTP-заголовка или пустую строку. UUID проверяет формат.
        # Неверное значение попадёт в except ValueError.
        key = uuid.UUID(request.headers.get("Idempotency-Key", ""))
    except ValueError:
        raise Invalid("Некорректный ключ заказа.")
    order = create_order(request.user, key, body(request))
    return JsonResponse(receipt(order), status=201)


# Сохраняем заказ и очищаем корзину одной транзакцией.
def create_order(user, key, data):
    # Сначала проверяем поля и вычисляем сумму. Далее with transaction.atomic()
    # объединяет чтение и запись. Если исключение выйдет из блока, Django откатит его
    # изменения.
    payload = order_data(data)
    with transaction.atomic():
        # При повторной отправке ищем заказ по владельцу и ключу.
        existing = Order.objects.filter(user=user, request_key=key).first()
        if existing:
            # Повтор с тем же ключом и прежними данными возвращает существующий заказ.
            # Если данные изменились, 409 сообщает о конфликте.
            if existing.payload != payload:
                raise Invalid("Данные заказа изменились.", 409)
            return existing
        # Внешние [] собирают список позиций. Внутренние {} оставляют в каждой только
        # код, вариант и количество, чтобы сравнить с форматом cart_rows.
        snapshot = [{k: item[k] for k in ("id", "variant", "qty")} for item in payload["items"]]
        # Перед записью сверяем состав заказа с текущей корзиной.
        if cart_rows(user) != snapshot:
            raise Invalid("Корзина изменилась. Обновите страницу и проверьте заказ.", 409)
        # create сохраняет заказ и возвращает объект с номером. Следующий delete
        # удаляет только строки корзины выбранного пользователя.
        order = Order.objects.create(user=user, request_key=key, payload=payload)
        CartItem.objects.filter(user=user).delete()
    return order


@endpoint("GET", private=True)
def detail(request, order_id):
    # Фильтр объединяет два условия через И. Заказ должен совпасть и по номеру, и по
    # владельцу. Для чужого заказа first() вернёт None.
    order = Order.objects.filter(pk=order_id, user=request.user).first()
    if not order:
        raise Invalid("Заказ не найден.", 404)
    return JsonResponse(receipt(order))


@endpoint("POST", private=True)
def pay(request, order_id):
    # Вложенные вызовы читаем изнутри: pay_order обновляет статус, receipt собирает
    # поля, JsonResponse отправляет JSON.
    return JsonResponse(receipt(pay_order(request.user, order_id)))


# Подтверждаем учебную оплату только у заказа этого покупателя.
@transaction.atomic
def pay_order(user, order_id):
    order = Order.objects.filter(pk=order_id, user=user).first()
    if not order:
        raise Invalid("Заказ не найден.", 404)
    if order.status == "pending":
        order.status = "demo_paid"
        # update_fields ограничивает запись полем status. Повторный вызов для уже
        # оплаченного заказа пропускает этот блок.
        order.save(update_fields=["status"])
    return order
