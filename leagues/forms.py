from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from .models import Competition, Division, Player, Profile, Team


class DateInput(forms.DateInput):
    input_type = "date"


class TimeInput(forms.TimeInput):
    input_type = "time"


class CompetitionForm(forms.ModelForm):
    class Meta:
        model = Competition
        fields = ["name", "kind", "location", "start_date", "weeks", "start_time", "end_time",
                  "game_minutes", "num_courts", "time_zone", "allow_player_scores", "playoffs", "playoff_night", "advance_count", "bronze_rule",
                  "bracket_format", "notes"]
        widgets = {
            "start_date": DateInput(), "start_time": TimeInput(), "end_time": TimeInput(),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }
        labels = {
            "kind": "Format", "weeks": "Weeks", "game_minutes": "Minutes per game",
            "num_courts": "Courts available", "time_zone": "Time zone", "allow_player_scores": "Players can enter scores",
            "advance_count": "Teams advancing", "bracket_format": "Bracket / playoff matches",
            "playoffs": "End-of-season playoffs", "playoff_night": "Play playoffs on an extra night",
            "bronze_rule": "Bronze medal",
        }

    def clean(self):
        data = super().clean()
        if data.get("start_time") and data.get("end_time") and data["end_time"] <= data["start_time"]:
            self.add_error("end_time", "End time must be after the start time.")
        if data.get("weeks") is not None and not 1 <= data["weeks"] <= 52:
            self.add_error("weeks", "Between 1 and 52 weeks.")
        if data.get("num_courts") is not None and not 1 <= data["num_courts"] <= 50:
            self.add_error("num_courts", "Between 1 and 50 courts.")
        if data.get("advance_count") is not None and not 2 <= data["advance_count"] <= 64:
            self.add_error("advance_count", "Between 2 and 64 teams.")
        if data.get("game_minutes") is not None and data["game_minutes"] < 5:
            self.add_error("game_minutes", "At least 5 minutes.")
        return data


class SignupForm(UserCreationForm):
    """Sign-up for both account types. First + last name become the display name.

    Player and organizer accounts are separate. The same email may be used once for each
    type, so someone who organizes and also plays can have both.
    """
    account_type = forms.ChoiceField(
        choices=Profile.ROLE_CHOICES, widget=forms.RadioSelect, label="I'm signing up as a",
        help_text="Players join leagues with a code and keep their match history. "
                  "Organizers create and run leagues.")
    first_name = forms.CharField(max_length=150, label="First name")
    last_name = forms.CharField(max_length=150, label="Last name")
    gender = forms.ChoiceField(
        choices=[("M", "Male"), ("F", "Female")], widget=forms.RadioSelect, required=False,
        label="Gender (players)",
        help_text="Players only: used to place you in men's, women's or mixed divisions.")
    email = forms.EmailField(label="Email address",
                             help_text="Never shown to other players or spectators.")

    field_order = ["account_type", "first_name", "last_name", "gender", "email", "username",
                   "password1", "password2"]

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ["first_name", "last_name", "email", "username"]

    def clean_first_name(self):
        return self.cleaned_data["first_name"].strip()

    def clean_last_name(self):
        return self.cleaned_data["last_name"].strip()

    def clean(self):
        data = super().clean()
        email, role = data.get("email"), data.get("account_type")
        if role == Profile.PLAYER and not data.get("gender"):
            self.add_error("gender", "Players: choose one so you can be added to the right division.")
        if email and role:
            email = email.strip().lower()
            data["email"] = email
            same_role = User.objects.filter(email__iexact=email)
            same_role = (same_role.filter(profile__role=role) if role == Profile.PLAYER
                         else same_role.exclude(profile__role=Profile.PLAYER))
            if same_role.exists():
                self.add_error("email", f"A {dict(Profile.ROLE_CHOICES)[role].lower()} account with this "
                                        "email already exists. Log in instead.")
        return data

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        if commit:
            user.save()
            role = self.cleaned_data["account_type"]
            Profile.objects.create(user=user, role=role,
                                   gender=self.cleaned_data.get("gender", "") if role == Profile.PLAYER else "")
        return user


class RosterForm(forms.Form):
    roster = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 12, "placeholder":
                                     "Jane Smith, F, Intermediate\n"
                                     "Bill Jones, M, Beginner, Men/Mixed\n"
                                     "Anne Lee, F, Advanced, Scramble"}),
        help_text="One player per line: Name, Gender (M/F), Level (Beginner/Intermediate/Advanced), "
                  "and optionally Division(s) separated by “/” (Men, Women, Mixed, Scramble).")


class PlayerForm(forms.ModelForm):
    class Meta:
        model = Player
        fields = ["name", "gender"]

    def __init__(self, *args, division=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.division = division
        allowed = division.allowed_gender() if division else None
        if allowed:
            self.fields["gender"].initial = allowed

    def clean(self):
        data = super().clean()
        allowed = self.division.allowed_gender()
        if allowed and data.get("gender") and data["gender"] != allowed:
            self.add_error("gender", f"{self.division} is {'men' if allowed == 'M' else 'women'} only.")
        if data.get("name") and self.division.players.filter(name__iexact=data["name"]).exists():
            self.add_error("name", "That name is already on the roster.")
        return data


class TeamForm(forms.ModelForm):
    player_1 = forms.ModelChoiceField(queryset=Player.objects.none())
    player_2 = forms.ModelChoiceField(queryset=Player.objects.none())

    class Meta:
        model = Team
        fields = ["name"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        qs = self.instance.division.players.filter(withdrawn=False)
        self.fields["player_1"].queryset = qs
        self.fields["player_2"].queryset = qs
        members = list(self.instance.players.all())
        if len(members) > 0:
            self.fields["player_1"].initial = members[0]
        if len(members) > 1:
            self.fields["player_2"].initial = members[1]

    def clean(self):
        data = super().clean()
        p1, p2 = data.get("player_1"), data.get("player_2")
        if p1 and p2:
            if p1 == p2:
                raise forms.ValidationError("Pick two different players.")
            if self.instance.division.kind == Division.MIXED and p1.gender == p2.gender:
                raise forms.ValidationError("Mixed teams need one man and one woman.")
        return data


class CourtCapsForm(forms.Form):
    def __init__(self, *args, divisions=(), suggested=None, **kwargs):
        super().__init__(*args, **kwargs)
        suggested = suggested or {}
        for d in divisions:
            self.fields[f"cap_{d.pk}"] = forms.IntegerField(
                min_value=0, max_value=50, initial=d.court_cap, label=str(d),
                help_text=f"Suggested: {suggested.get(d.pk, 0)}")
            self.fields[f"minutes_{d.pk}"] = forms.IntegerField(
                min_value=0, max_value=240, initial=d.match_minutes or None, required=False,
                label="Minutes / match",
                help_text=f"Empty = {d.competition.game_minutes} (the competition's setting)")
            if not d.is_scramble:  # scramble: everyone partners once, so the count is automatic
                self.fields[f"games_{d.pk}"] = forms.IntegerField(
                    min_value=1, max_value=20, initial=d.games_per_session, label="Matches / week")


class PlayoffForm(forms.ModelForm):
    """Turn on end-of-season playoffs for a league (at the start or once the season is done)."""
    class Meta:
        model = Competition
        fields = ["advance_count", "bracket_format", "bronze_rule", "playoff_night"]
        labels = {"advance_count": "Teams advancing from each division",
                  "bracket_format": "Playoff matches", "playoff_night": "Play playoffs on an extra night",
                  "bronze_rule": "Bronze medal"}

    def clean_advance_count(self):
        n = self.cleaned_data["advance_count"]
        if not 2 <= n <= 64:
            raise forms.ValidationError("Between 2 and 64 teams.")
        return n
