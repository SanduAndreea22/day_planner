from django.contrib import admin
from .models import Quote, Day, TimeBlock, UserProfile, EveningReflection, Feedback, Habit, BrainDumpItem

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
