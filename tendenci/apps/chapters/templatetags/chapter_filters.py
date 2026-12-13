from django.template import Library


register = Library()


@register.filter
def is_chapter_leader(chapter, user):
    """
    Check if this user is a leader of the chapter. Returns True/False.
    """
    return chapter.is_chapter_leader(user)
