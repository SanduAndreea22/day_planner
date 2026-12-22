from django.contrib import admin
from .models import Quote, Day, TimeBlock, UserProfile, EveningReflection, Feedback, Subscription, BillingEvent, Habit, BrainDumpItem, JournalEntry, SleepLog, Note, YearPlan

@admin.register(Quote)
class QuoteAdmin(admin.ModelAdmin):
    list_display = ("short_text", "mood", "active")
    list_filter = ("active", "mood")
    search_fields = ("text",)

    @admin.display(description="Text")
    def short_text(self, obj):
        return obj.text[:50]

@admin.register(Day)
class DayAdmin(admin.ModelAdmin):
    list_display = ("user", "date", "mood", "is_closed")
    list_filter = ("is_closed", "mood")
    date_hierarchy = "date"

@admin.register(TimeBlock)
class TimeBlockAdmin(admin.ModelAdmin):
    list_display = ("title", "day", "start_time", "end_time", "completed")

@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "nickname")
    search_fields = ("user__email", "nickname")

@admin.register(EveningReflection)
class EveningReflectionAdmin(admin.ModelAdmin):
    list_display = ("day", "created_at")

@admin.register(Feedback)
class FeedbackAdmin(admin.ModelAdmin):
    list_display = ("user", "created_at")
    list_filter = ("created_at",)
    search_fields = ("user__email", "message")




@admin.register(Habit)
class HabitAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "archived")

@admin.register(BrainDumpItem)
class BrainDumpItemAdmin(admin.ModelAdmin):
    list_display = ("text", "user", "kind", "done")
    list_filter = ("kind", "done")


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ("user", "status", "trial_ends_at", "current_period_end", "cancel_at_period_end")
    list_filter = ("status", "cancel_at_period_end")
    search_fields = ("user__email",)
    list_select_related = ("user",)
    raw_id_fields = ("user",)
    readonly_fields = ("created_at", "updated_at", "last_provider_event_at")


@admin.register(BillingEvent)
class BillingEventAdmin(admin.ModelAdmin):
    """A read-only history of what Stripe told us."""
    list_display = ("provider_created_at", "event_type", "outcome", "user", "object_id")
    list_filter = ("outcome", "event_type")
    search_fields = ("event_id", "object_id", "user__email")
    list_select_related = ("user",)
    raw_id_fields = ("user",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(JournalEntry)
class JournalEntryAdmin(admin.ModelAdmin):
    # Personal writing: the admin shows that an entry exists, never its text.
    list_display = ("user", "date", "mood")
    exclude = ("text", "question")


@admin.register(SleepLog)
class SleepLogAdmin(admin.ModelAdmin):
    # Body data: the admin shows that a day exists, never the values.
    list_display = ("user", "date")
    exclude = ("hours", "rested", "energy")


@admin.register(Note)
class NoteAdmin(admin.ModelAdmin):
    # Personal writing: the admin shows that a note exists, never its content.
    list_display = ("user", "created_at")
    exclude = ("title", "text")


@admin.register(YearPlan)
class YearPlanAdmin(admin.ModelAdmin):
    # Personal writing: the admin shows that a year exists, never its content.
    list_display = ("user", "year")
    exclude = ("word", "feeling", "review_well", "review_leave")
