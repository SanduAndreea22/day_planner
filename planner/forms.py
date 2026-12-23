import uuid

from django import forms
from django.contrib.auth.models import User
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from .models import UserProfile, TimeBlock, Feedback

class RegisterForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("label_suffix", "")
        super().__init__(*args, **kwargs)

    password1 = forms.CharField(
        label="Parolă",
        max_length=128,
        widget=forms.PasswordInput(attrs={
            "placeholder": "Alege o parolă",
            "autocomplete": "new-password"
        })
    )

    password2 = forms.CharField(
        label="Confirmă parola",
        max_length=128,
        widget=forms.PasswordInput(attrs={
            "placeholder": "Scrie parola din nou",
            "autocomplete": "new-password"
        })
    )

    class Meta:
        model = User
        fields = ["email"]
        labels = {"email": "Adresa de email"}
        widgets = {
            "email": forms.EmailInput(attrs={"placeholder": "nume@exemplu.ro"})
        }
        error_messages = {
            "email": {"invalid": "Asta nu arată ca o adresă de email."},
        }

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("Există deja un cont cu acest email. Încearcă să intri în cont.")
        return email

    def clean(self):
        cleaned_data = super().clean()
        p1 = cleaned_data.get("password1")
        p2 = cleaned_data.get("password2")

        if p1 and p2:
            if p1 != p2:
                raise ValidationError("Cele două parole nu se potrivesc. Încearcă din nou.")
            # Pass the user so the "too similar to your email" check actually runs,
            # and attach the messages to the field so every one of them is shown.
            self.instance.email = cleaned_data.get("email", "")
            try:
                validate_password(p1, self.instance)
            except ValidationError as exc:
                self.add_error("password1", exc)

        return cleaned_data

    def save(self, commit=True):
        user = super().save(commit=False)
        email = self.cleaned_data["email"].lower()
        # A random suffix instead of a sequential count avoids a race
        # condition where two concurrent sign-ups compute the same username
        # and one fails with an uncaught IntegrityError.
        user.username = f"user_{uuid.uuid4().hex[:12]}"
        user.email = email
        user.set_password(self.cleaned_data["password1"])
        if commit:
            user.save()
        return user

class EmailAuthenticationForm(forms.Form):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("label_suffix", "")
        super().__init__(*args, **kwargs)

    email = forms.EmailField(
        label="Email",
        widget=forms.EmailInput(attrs={"placeholder": "nume@exemplu.ro"}),
        error_messages={"invalid": "Asta nu arată ca o adresă de email."},
    )
    password = forms.CharField(
        label="Parolă",
        max_length=128,
        widget=forms.PasswordInput(attrs={"placeholder": "Parola ta"})
    )

    def clean(self):
        cleaned_data = super().clean()
        email = cleaned_data.get("email", "").lower()
        password = cleaned_data.get("password")

        if not email or not password:
            raise ValidationError("Scrie și emailul, și parola.")

        # The database allows one account per address (any letter case), so this finds at most one.
        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            raise ValidationError("Email sau parolă greșită.")

        user = authenticate(username=user.username, password=password)

        if user is None:
            raise ValidationError("Email sau parolă greșită.")

        self.user = user
        return cleaned_data

    def get_user(self):
        return self.user

class ProfileForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("label_suffix", "")
        super().__init__(*args, **kwargs)

    class Meta:
        model = UserProfile
        fields = ["nickname", "bio"]

        labels = {
            "nickname": "Cum să te strige Zori?",
            "bio": "Despre tine",
        }

        help_texts = {
            "nickname": "Poate fi numele tău, o poreclă sau orice îți place.",
            "bio": "Opțional. O propoziție ajunge. Doar tu vezi asta.",
        }

        widgets = {
            "nickname": forms.TextInput(attrs={
                "id": "nickname",
                "class": "profile-input",
                "maxlength": 20,
                "placeholder": "Ana",
            }),
            "bio": forms.Textarea(attrs={
                "id": "bio",
                "class": "profile-textarea",
                "rows": 4,
                "maxlength": 200,
                "placeholder": "O propoziție despre tine, sau lasă gol."
            }),
        }

class TimeBlockForm(forms.ModelForm):
    class Meta:
        model = TimeBlock
        fields = ["title", "start_time", "end_time"]

class FeedbackForm(forms.ModelForm):
    class Meta:
        model = Feedback
        fields = ["message"]
        labels = {"message": "Mesajul tău"}
        widgets = {
            "message": forms.Textarea(attrs={
                "rows": 5,
                "maxlength": 1000,
                "placeholder": "Scrie orice: o problemă, o idee, ceva neclar…",
            })
        }
