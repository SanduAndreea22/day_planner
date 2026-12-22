import pytest
from django.urls import reverse

from planner.models import Course, Lesson


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="i1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="i2", password="pass12345")


@pytest.mark.django_db
def test_requires_login(client):
    for name in ("courses", "course_new"):
        assert client.get(reverse(name)).status_code == 302


@pytest.mark.django_db
def test_empty_page_invites_a_first_subject(client, user):
    client.force_login(user)
    html = client.get(reverse("courses")).content.decode()
    assert "Încă nu ai niciun subiect" in html and reverse("course_new") in html


@pytest.mark.django_db
def test_create_goes_to_its_page(client, user):
    client.force_login(user)
    response = client.post(reverse("course_new"), {"name": "  Design  în Canva ", "source": "Curs online", "url": "https://example.com/curs", "status": "learning"})
    c = Course.objects.get()
    assert response.url == reverse("course", args=[c.id])
    assert (c.name, c.source, c.url, c.status) == ("Design în Canva", "Curs online", "https://example.com/curs", "learning")


@pytest.mark.django_db
def test_only_web_links_are_accepted(client, user):
    client.force_login(user)
    for bad in ("javascript:alert(1)", "data:text/html,x", "ftp://x.com", "example.com", "https://a b.com", "https://x.com/" + "a" * 300):
        client.post(reverse("course_new"), {"name": "x", "url": bad})
    assert not Course.objects.exists()
    client.post(reverse("course_new"), {"name": "x", "url": "HTTP://Example.com"})
    assert Course.objects.count() == 1


@pytest.mark.django_db
def test_link_is_rendered_safely(client, user):
    client.force_login(user)
    c = Course.objects.create(user=user, name="x", url="https://example.com/a?b=1&c=2")
    html = client.get(reverse("course", args=[c.id])).content.decode()
    assert 'rel="noopener noreferrer nofollow"' in html and 'target="_blank"' in html


@pytest.mark.django_db
def test_validation_and_limit(client, user):
    client.force_login(user)
    for bad in ({"name": " "}, {"name": "x", "status": "nope"}):
        client.post(reverse("course_new"), bad)
    assert not Course.objects.exists()
    client.post(reverse("course_new"), {"name": "n" * 200, "source": "s" * 300})
    c = Course.objects.get()
    assert (len(c.name), len(c.source)) == (80, 100)
    Course.objects.bulk_create([Course(user=user, name=f"c{n}") for n in range(99)])
    client.post(reverse("course_new"), {"name": "în plus"})
    assert Course.objects.filter(user=user).count() == 100


@pytest.mark.django_db
def test_lessons_drive_status_and_progress(client, user):
    client.force_login(user)
    c = Course.objects.create(user=user, name="x")
    for text in ("a", "b", "c", "d"):
        client.post(reverse("lesson_add", args=[c.id]), {"text": text})
    lessons = list(c.lessons.all())
    c.refresh_from_db()
    assert c.status == "to_start"
    client.post(reverse("lesson", args=[lessons[0].id]), {"action": "toggle"})
    c.refresh_from_db()
    assert c.status == "learning"
    assert client.get(reverse("courses")).context["courses"][0].progress == 25
    for l in lessons[1:]:
        client.post(reverse("lesson", args=[l.id]), {"action": "toggle"})
    c.refresh_from_db()
    assert c.status == "done"
    client.post(reverse("lesson", args=[lessons[3].id]), {"action": "toggle"})      # unticking reopens
    c.refresh_from_db()
    assert c.status == "learning"
    client.post(reverse("lesson", args=[lessons[3].id]), {"action": "delete"})      # 3 of 3 left, all done
    c.refresh_from_db()
    assert c.status == "done"


@pytest.mark.django_db
def test_a_new_lesson_reopens_a_finished_subject(client, user):
    client.force_login(user)
    c = Course.objects.create(user=user, name="x", status="done")
    client.post(reverse("lesson_add", args=[c.id]), {"text": "a"})
    c.refresh_from_db()
    assert c.status == "to_start"


@pytest.mark.django_db
def test_status_is_set_by_hand_only_without_lessons(client, user):
    client.force_login(user)
    c = Course.objects.create(user=user, name="x")
    client.post(reverse("course_edit", args=[c.id]), {"name": "x", "status": "done"})
    c.refresh_from_db()
    assert c.status == "done"
    Lesson.objects.create(course=c, text="a")
    client.post(reverse("course_edit", args=[c.id]), {"name": "y", "status": "done"})
    c.refresh_from_db()
    assert c.name == "y" and c.status == "done"                                       # unchanged by the form, no sync needed here
    Lesson.objects.all().update(done=False)
    client.post(reverse("lesson_add", args=[c.id]), {"text": "b"})
    c.refresh_from_db()
    assert c.status == "to_start"
    client.post(reverse("course_edit", args=[c.id]), {"name": "y", "status": "done"})
    c.refresh_from_db()
    assert c.status == "to_start"


@pytest.mark.django_db
def test_empty_lesson_and_lesson_limit(client, user):
    client.force_login(user)
    c = Course.objects.create(user=user, name="x")
    client.post(reverse("lesson_add", args=[c.id]), {"text": " "})
    assert not c.lessons.exists()
    Lesson.objects.bulk_create([Lesson(course=c, text=f"l{n}", position=n) for n in range(40)])
    client.post(reverse("lesson_add", args=[c.id]), {"text": "în plus"})
    assert c.lessons.count() == 40


@pytest.mark.django_db
def test_takeaway_saves_and_is_cut(client, user):
    client.force_login(user)
    c = Course.objects.create(user=user, name="x")
    client.post(reverse("course", args=[c.id]), {"takeaway": "  Am învățat să export  "})
    c.refresh_from_db()
    assert c.takeaway == "Am învățat să export"
    client.post(reverse("course", args=[c.id]), {"takeaway": "k" * 2000})
    c.refresh_from_db()
    assert len(c.takeaway) == 600


@pytest.mark.django_db
def test_filter_edit_and_delete(client, user):
    client.force_login(user)
    Course.objects.create(user=user, name="A", status="learning")
    c = Course.objects.create(user=user, name="B", status="done")
    assert [x.name for x in client.get(reverse("courses"), {"stare": "learning"}).context["courses"]] == ["A"]
    assert len(client.get(reverse("courses"), {"stare": "ceva"}).context["courses"]) == 2
    client.post(reverse("course_edit", args=[c.id]), {"name": " ", "status": "done"})
    c.refresh_from_db()
    assert c.name == "B"
    client.post(reverse("course_edit", args=[c.id]), {"action": "delete"})
    assert not Course.objects.filter(id=c.id).exists()


@pytest.mark.django_db
def test_another_users_subject_is_off_limits(client, user, other):
    c = Course.objects.create(user=other, name="Secret", takeaway="privat")
    l = Lesson.objects.create(course=c, text="lecție privată")
    client.force_login(user)
    assert client.get(reverse("course", args=[c.id])).status_code == 404
    assert client.post(reverse("course", args=[c.id]), {"takeaway": "furat"}).status_code == 404
    assert client.get(reverse("course_edit", args=[c.id])).status_code == 404
    assert client.post(reverse("course_edit", args=[c.id]), {"action": "delete"}).status_code == 404
    assert client.post(reverse("lesson_add", args=[c.id]), {"text": "x"}).status_code == 404
    assert client.post(reverse("lesson", args=[l.id]), {"action": "delete"}).status_code == 404
    assert "Secret" not in client.get(reverse("courses")).content.decode()
    c.refresh_from_db()
    assert c.takeaway == "privat" and c.lessons.count() == 1


@pytest.mark.django_db
def test_text_is_escaped(client, user):
    client.force_login(user)
    c = Course.objects.create(user=user, name="<script>alert(1)</script>", source="<script>alert(2)</script>", takeaway="</textarea><script>alert(3)</script>")
    Lesson.objects.create(course=c, text="<script>alert(4)</script>")
    for url in (reverse("courses"), reverse("course", args=[c.id]), reverse("course_edit", args=[c.id])):
        html = client.get(url).content.decode()
        for n in "1234":
            assert f"<script>alert({n})</script>" not in html


@pytest.mark.django_db
def test_mutating_endpoints_are_post_only(client, user):
    client.force_login(user)
    c = Course.objects.create(user=user, name="x")
    l = Lesson.objects.create(course=c, text="a")
    assert client.get(reverse("lesson_add", args=[c.id])).status_code == 405
    assert client.get(reverse("lesson", args=[l.id])).status_code == 405


@pytest.mark.django_db
def test_search_menu_export_and_account_deletion(client, user):
    import io, zipfile
    client.force_login(user)
    c = Course.objects.create(user=user, name="Engleză", takeaway="verbe neregulate")
    Lesson.objects.create(course=c, text="Timpurile verbale", done=True)
    assert reverse("course", args=[c.id]) in client.get(reverse("search"), {"q": "neregulate"}).content.decode()
    assert f'href="{reverse("courses")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "[x] Timpurile verbale" in zf.read("learning.csv").decode()
    user.delete()
    assert not (Course.objects.exists() or Lesson.objects.exists())
