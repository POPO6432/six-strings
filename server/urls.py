# from указывает модуль, import выбирает из него нужное имя. settings даёт доступ к
# настройкам текущего проекта.
from django.conf import settings
from django.urls import path, re_path
from django.views.static import serve
# Точка означает текущий пакет server. После импорта обращаемся к функциям через имя
# модуля, например pages.cart.
from . import pages, views

# Django ищет список именно с таким именем. Квадратные скобки задают список, запятые
# отделяют правила. Django проверяет пути сверху вниз до первого совпадения. Начальный
# / уже убран, параметры после ? в сопоставлении не участвуют.
urlpatterns = [
    # Адреса API возвращают данные в формате JSON.
    # Вызов path(...) создаёт правило. Первый аргумент — путь, второй — функция без
    # скобок. Django вызовет views.session(request), когда придёт запрос. Допустимые
    # HTTP-методы проверяет декоратор в views.py.
    path("api/session", views.session),
    # Третий аргумент — словарь дополнительных параметров. Для регистрации Django
    # вызовет views.account(request, action="register"). Вторая строка передаёт той же
    # функции действие login.
    path("api/auth/register", views.account, {"action": "register"}),
    path("api/auth/login", views.account, {"action": "login"}),
    # POST завершает текущую сессию. Клиент передаёт её cookie вместе с запросом.
    path("api/auth/logout", views.sign_out),
    # POST передаёт JSON с кодом товара, вариантом и изменением количества.
    path("api/cart", views.change_cart),
    # Один путь обслуживает два действия. GET читает историю, POST создаёт заказ.
    path("api/orders", views.orders),
    # В угловых скобках слева от двоеточия стоит преобразователь uuid, справа — имя
    # аргумента. Django проверяет формат и передаёт объект UUID как order_id. Проверку
    # владельца выполняет views.detail.
    path("api/orders/<uuid:order_id>", views.detail),
    # Суффикс /pay-demo направляет POST в отдельный обработчик подтверждения оплаты.
    path("api/orders/<uuid:order_id>/pay-demo", views.pay),
    # Адреса страниц ведут к обработчикам HTML в pages.py.
    # Пустой путь соответствует главной странице /. name="home" задаёт имя маршрута. По
    # нему redirect("home") находит адрес для перенаправления.
    path("", pages.home, name="home"),
    # Например, из /product/volt/ Django извлечёт строку "volt" и вызовет
    # pages.product(request, product_id="volt"). slug допускает латинские буквы, цифры,
    # дефис и подчёркивание.
    path("product/<slug:product_id>/", pages.product, name="product"),
    # action определяет логику auth, а name позволяет шаблону получить адрес через тег
    # {% url 'login' %}.
    path("login/", pages.auth, {"action": "login"}, name="login"),
    path("register/", pages.auth, {"action": "register"}, name="register"),
    # Выход меняет сессию, поэтому pages.leave принимает POST.
    path("logout/", pages.leave, name="logout"),
    # GET открывает личную историю. Декоратор login_required отправляет гостя на вход.
    path("account/", pages.profile, name="profile"),
    # Браузер открывает /cart/ через GET и отправляет сюда же форму через POST. В
    # отличие от адреса API выше, здесь важен завершающий слеш.
    path("cart/", pages.cart, name="cart"),
    # В /checkout/?method=courier маршрут выбирает checkout, а значение courier функция
    # читает из request.GET.
    path("checkout/", pages.checkout, name="checkout"),
    # redirect("order", order_id=order.pk) подставляет номер заказа в этот путь.
    path("order/<uuid:order_id>/", pages.order, name="order"),
    # По этим адресам браузер получает изображения и стили.
    # re_path принимает регулярное выражение. Префикс r сохраняет обратные слеши. ^ и $
    # ограничивают совпадение всей строкой, | разделяет варианты, а \. обозначает точку
    # в расширении файла.
    re_path(r"^(?P<path>images/[a-z0-9-]+\.webp|pick\.svg|style\.css)$", serve,
            # Группа (?P<path>...) передаёт путь в serve. document_root задаёт папку
            # public, от которой отсчитывается путь к файлу.
            {"document_root": settings.PUBLIC_DIR}),
]
