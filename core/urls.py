from django.conf import settings
from django.contrib import admin

from planner.decorators import ratelimit_post
from django.urls import path, include

# Wrong admin passwords are throttled per address, like the public login.
admin.site.login = ratelimit_post("admin_login", limit=10, period_seconds=900)(admin.site.login)

urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path('', include('planner.urls')),
]
