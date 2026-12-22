from django.contrib.auth.password_validation import MinimumLengthValidator
from django.core.exceptions import ValidationError


class RomanianMinimumLengthValidator(MinimumLengthValidator):
    """Django's own Romanian catalogue has no text for this rule, so it would
    show up in English next to the other (translated) password messages."""

    def validate(self, password, user=None):
        if len(password) < self.min_length:
            raise ValidationError(
                f"Parola e prea scurtă: are nevoie de cel puțin {self.min_length} caractere.",
                code="password_too_short",
            )

    def get_help_text(self):
        return f"Parola trebuie să aibă cel puțin {self.min_length} caractere."
