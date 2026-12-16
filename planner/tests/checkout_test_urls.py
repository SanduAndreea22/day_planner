"""URL config for tests only: the app's URLs plus a stand-in 'checkout' page."""
from django.http import HttpResponse
from django.urls import include, path

urlpatterns = [
    path("checkout-stub/", lambda request: HttpResponse("stub"), name="checkout"),
    path("", include("core.urls")),
]
