import pytest
from django.urls import reverse
from datetime import date, time
from planner.models import Day, TimeBlock

@pytest.mark.django_db
def test_mood_chart_view(client, django_user_model):
    user = django_user_model.objects.create_user(username="user12", password="pass12345")
    client.force_login(user)
    Day.objects.create(user=user, date=date.today(), mood="good")

    url = reverse("mood_chart")
    response = client.get(url)
    assert response.status_code == 200
    assert "days" in response.context



