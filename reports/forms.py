"""Django forms for Trackify web interface."""

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.core.exceptions import ValidationError
from django.utils import timezone

from reports.models import Report
from reports.services.images import validate_uploaded_image

User = get_user_model()


class TrackifyRegistrationForm(UserCreationForm):
    """User registration form enforcing unique case-insensitive email and Django password rules."""

    email = forms.EmailField(
        required=True,
        widget=forms.EmailInput(attrs={"class": "form-control", "placeholder": "you@university.edu"}),
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs.update(
            {"class": "form-control", "placeholder": "Choose a username"}
        )
        self.fields["password1"].widget.attrs.update(
            {"class": "form-control", "placeholder": "Create a strong password"}
        )
        self.fields["password2"].widget.attrs.update(
            {"class": "form-control", "placeholder": "Confirm your password"}
        )

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("An account with this email address already exists.")
        return email

    def save(self, commit=True):
        if commit:
            return User.objects.create_user(
                username=self.cleaned_data["username"],
                email=self.cleaned_data["email"],
                password=self.cleaned_data["password1"],
            )
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        return user


class TrackifyAuthenticationForm(AuthenticationForm):
    """Bootstrap-styled login form."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs.update(
            {"class": "form-control", "placeholder": "Username"}
        )
        self.fields["password"].widget.attrs.update(
            {"class": "form-control", "placeholder": "Password"}
        )


class ReportForm(forms.ModelForm):
    """Form for creating a LOST or FOUND item report."""

    event_datetime = forms.DateTimeField(
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local", "class": "form-control"},
            format="%Y-%m-%dT%H:%M",
        ),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"],
        help_text="Approximate date and time when the item was lost or found.",
    )

    class Meta:
        model = Report
        fields = (
            "report_type",
            "category",
            "custom_category",
            "item_subcategory",
            "title",
            "description",
            "brand_model",
            "color",
            "material",
            "distinctive_features",
            "location",
            "event_datetime",
            "image",
            "is_feed_visible",
            "show_image_in_feed",
            "verification_question",
        )
        labels = {
            "report_type": "Report Type",
            "category": "Item Category",
            "custom_category": "Custom Category",
            "item_subcategory": "Item Type / Subcategory (optional)",
            "title": "Item Title",
            "description": "Description",
            "brand_model": "Brand / Manufacturer / Issuer (optional)",
            "color": "Color (optional)",
            "material": "Material (optional)",
            "distinctive_features": "Distinctive Characteristics (optional)",
            "location": "Location",
            "image": "Optional Photograph",
            "is_feed_visible": "Show this LOST report in the community Discovery Feed",
            "show_image_in_feed": "Allow displaying uploaded photo in the Discovery Feed (non-sensitive categories only)",
            "verification_question": "Private Verification Question",
        }
        widgets = {
            "report_type": forms.Select(attrs={"class": "form-select", "id": "id_report_type"}),
            "category": forms.Select(attrs={"class": "form-select", "id": "id_category"}),
            "custom_category": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "id": "id_custom_category",
                    "placeholder": "e.g., Camping Gear, Camera Tripod, Musical Accessories",
                }
            ),
            "item_subcategory": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "id": "id_item_subcategory",
                    "list": "subcategory-datalist",
                    "placeholder": "Select a suggestion or type your specific item type",
                }
            ),
            "title": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "id": "id_title",
                    "placeholder": "e.g., Brown Leather Bi-Fold Wallet",
                }
            ),
            "description": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 4,
                    "placeholder": "Describe the item clearly without sharing private identity, card, or contact numbers.",
                }
            ),
            "brand_model": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "id": "id_brand_model",
                    "placeholder": "e.g., Brand, maker, publisher, or issuing bank (optional)",
                }
            ),
            "color": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "e.g., Black, Navy Blue, Silver"}
            ),
            "material": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "id": "id_material",
                    "placeholder": "e.g., Leather, Nylon, Stainless Steel, Metal (optional)",
                }
            ),
            "distinctive_features": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 2,
                    "placeholder": "Stickers, scratches, engraving, pattern, charm, clasp, compartments...",
                }
            ),
            "location": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "e.g., University Main Library, Cafeteria, Parking Gate",
                }
            ),
            "image": forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
            "is_feed_visible": forms.CheckboxInput(attrs={"class": "form-check-input", "id": "id_is_feed_visible"}),
            "show_image_in_feed": forms.CheckboxInput(attrs={"class": "form-check-input", "id": "id_show_image_in_feed"}),
            "verification_question": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "id": "id_verification_question",
                    "placeholder": "e.g., What unique detail, charm, engraving, or non-sensitive content is inside?",
                }
            ),
        }

    def clean_event_datetime(self):
        dt = self.cleaned_data.get("event_datetime")
        if dt is None:
            raise ValidationError("Event date and time are required.")
        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt, timezone.get_current_timezone())
        if dt > timezone.now():
            raise ValidationError("Event date and time cannot be in the future.")
        return dt

    def clean_image(self):
        image = self.cleaned_data.get("image")
        if not image:
            return None
        return validate_uploaded_image(image)

    def clean(self):
        cleaned = super().clean()
        report_type = cleaned.get("report_type")
        category = cleaned.get("category")
        custom_cat = (cleaned.get("custom_category") or "").strip()
        question = (cleaned.get("verification_question") or "").strip()

        if category == Report.Category.OTHER and not custom_cat:
            self.add_error(
                "custom_category",
                "Please enter a custom category when selecting Other Belongings.",
            )
        elif category != Report.Category.OTHER:
            cleaned["custom_category"] = ""

        if report_type == Report.ReportType.FOUND and not question:
            self.add_error(
                "verification_question",
                "Found reports require a private verification question for the owner to answer.",
            )
        elif report_type == Report.ReportType.LOST and question:
            self.add_error(
                "verification_question",
                "Lost reports must not include a verification question.",
            )
        return cleaned


class ClaimForm(forms.Form):
    """Form for the lost-item owner to answer the finder's verification question."""

    answer = forms.CharField(
        label="Verification Answer",
        widget=forms.Textarea(
            attrs={
                "class": "form-control",
                "rows": 3,
                "placeholder": "Provide specific details only the true owner would know...",
            }
        ),
    )


class ContactConsentForm(forms.Form):
    """Form for giving consent to share contact details and an optional note."""

    consent = forms.BooleanField(
        required=True,
        label="I consent to share my registered email and optional contact note with the other participant.",
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    contact_note = forms.CharField(
        required=False,
        label="Optional Contact Note (e.g., preferred campus meetup spot or phone number)",
        widget=forms.Textarea(
            attrs={
                "class": "form-control",
                "rows": 2,
                "placeholder": "Optional phone/WhatsApp or preferred meetup time at Student Center...",
            }
        ),
    )
