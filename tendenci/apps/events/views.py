# NOTE: When updating the registration scheme be sure to check with the
# anonymous registration impementation of events in the registration
# module.


import re
import calendar
import itertools
import os
import subprocess
import time
import xlwt
from collections import OrderedDict

from datetime import datetime, date, timedelta
from decimal import Decimal
from copy import deepcopy
import dateutil.parser as dparser

from django.db.models import Q
from django.utils.translation import gettext_lazy as _
import simplejson as json
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.shortcuts import get_object_or_404, redirect
from django.http import HttpResponseRedirect, Http404, HttpResponse, JsonResponse, StreamingHttpResponse
from django.http import QueryDict
from django.urls import reverse
from django.contrib import messages
from django.template.loader import render_to_string
from django.utils.formats import date_format
from django.template.defaultfilters import slugify
from django.forms.formsets import formset_factory
from django.forms.models import BaseModelFormSet, modelformset_factory
from django.views.decorators.csrf import csrf_exempt
from django.db import connection
from django.db.models import F
from django.contrib.auth.models import User
from django.views.decorators.csrf import csrf_protect
from django.utils import timezone

from tendenci.libs.utils import python_executable
from tendenci.apps.base.decorators import password_required
from tendenci.apps.base.http import Http403
from tendenci.apps.site_settings.utils import get_setting
from tendenci.apps.perms.decorators import is_enabled, superuser_required
from tendenci.apps.perms.utils import (
    has_perm,
    get_notice_recipients,
    get_query_filters,
    update_perms_and_save,
    has_view_perm,
    assign_files_perms)
from tendenci.apps.event_logs.models import EventLog
from tendenci.apps.meta.models import Meta as MetaTags
from tendenci.apps.meta.forms import MetaForm
from tendenci.apps.files.models import File
from tendenci.apps.theme.shortcuts import themed_response as render_to_resp
from tendenci.apps.imports.forms import ImportForm
from tendenci.apps.imports.models import Import
from tendenci.apps.base.utils import convert_absolute_urls, checklist_update
from tendenci.apps.imports.utils import (
    render_excel)
from tendenci.apps.base.http import HttpCustomResponseRedirect

from tendenci.apps.discounts.models import Discount
from tendenci.apps.notifications import models as notification
from tendenci.apps.events.ics.utils import run_precreate_ics
from tendenci.apps.user_groups.models import Group

from tendenci.apps.events.models import (
    Event,
    EventStaff,
    CEUCategory,
    Registration,
    Registrant,
    RegistrantChildEvent,
    RegistrantCredits,
    Speaker,
    Organizer,
    Sponsor,
    Type,
    RegConfPricing,
    Addon,
    AddonOption,
    CustomRegForm,
    CustomRegFormEntry,
    CustomRegField,
    CustomRegFieldEntry,
    RegAddonOption,
    RegistrationConfiguration,
    EventPhoto,
    Place,
    RecurringEvent,
    EventFile)
from tendenci.apps.events.forms import (
    attendance_dates_callback,
    EventForm,
    EventCreditForm,
    Reg8nEditForm,
    ChildEventRegistrationForm,
    EventCheckInForm,
    PlaceForm,
    SpeakerBaseFormSet,
    SpeakerForm,
    StaffForm,
    OrganizerForm,
    SponsorForm,
    TypeForm,
    MessageAddForm,
    RegistrationForm,
    RegistrantForm,
    FreePassCheckForm,
    RegistrantBaseFormSet,
    Reg8nConfPricingForm,
    PendingEventForm,
    AddonForm,
    AddonOptionForm,
    AddonOptionBaseModelFormSet,
    FormForCustomRegForm,
    RegConfPricingBaseModelFormSet,
    GlobalRegistrantSearchForm,
    EventICSForm,
    EmailForm,
    DisplayAttendeesForm,
    ReassignTypeForm,
    EventRegistrantSearchForm,
    MemberRegistrationForm,
    ApplyRecurringChangesForm,
    EventSearchForm,
    EventMonthForm,
    EventExportForm,
    EventSimpleSearchForm,
    EventReportFilterForm,
    GratuityForm,
    management_forms_tampered,
    AssetsPurchaseForm,
    EventFileForm,
    EventFileSearchForm)
from tendenci.apps.events.utils import (
    email_registrants,
    render_event_email,
    get_default_reminder_template,
    add_registration,
    get_registrants_prices,
    registration_has_started,
    registration_has_ended,
    registration_earliest_time,
    get_pricing,
    clean_price,
    get_event_spots_taken,
    get_calendar_data,
    get_ics_defaults,
    get_ievent,
    get_vevents,
    copy_event,
    email_admins,
    get_active_days,
    get_ACRF_queryset,
    get_custom_registrants_initials,
    handle_registration_payment,
    render_registrant_excel,
    event_import_process,
    create_member_registration,
    get_recurrence_dates,
    get_week_days,
    get_next_month,
    get_prev_month,
    iter_child_event_registrants,
    replace_qr_code)
from tendenci.apps.events.addons.forms import RegAddonForm
from tendenci.apps.events.addons.formsets import RegAddonBaseFormSet
from tendenci.apps.events.addons.utils import get_available_addons


def custom_reg_form_preview(request, id, template_name="events/custom_reg_form_preview.html"):
    """
    Preview a custom registration form.
    """
    form = get_object_or_404(CustomRegForm, id=id)

    form_for_form = FormForCustomRegForm(
        request.POST or None,
        request.FILES or None,
        custom_reg_form=form,
        user=request.user)

    for field in form_for_form.fields:
        try:
            form_for_form.fields[field].initial = request.GET.get(field, '')
        except:
            pass

    context = {"form": form, "form_for_form": form_for_form}
    return render_to_resp(request=request, template_name=template_name, context=context)


@login_required
def event_custom_reg_form_list(request, event_id, template_name="events/event_custom_reg_form_list.html"):
    """
    List custom registration forms for this event.
    """
    event = get_object_or_404(Event.objects.get_all(), pk=event_id)
    if not has_perm(request.user, 'events.change_event', event):
        raise Http403

    reg_conf = event.registration_configuration
    regconfpricings = reg_conf.regconfpricing_set.all()

    if reg_conf.use_custom_reg_form:
        if reg_conf.bind_reg_form_to_conf_only:
            reg_conf.reg_form.form_for_form = FormForCustomRegForm(
                custom_reg_form=reg_conf.reg_form,
                event=event)
        else:
            for price in regconfpricings:
                price.reg_form.form_for_form = FormForCustomRegForm(custom_reg_form=price.reg_form)

    context = {
        'event': event,
        'reg_conf': reg_conf,
        'regconfpricings': regconfpricings
    }

    return render_to_resp(request=request, template_name=template_name, context=context)


@is_enabled('events')
@login_required
def zoom(request, event_id, template_name="events/zoom.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=event_id)

    if not event.zoom_api_configuration:
        raise Http404

    registrant = event.get_registrant_by_user(request.user)

    # If the user is not a registrant of this event or not paid, don't connect to Zoom
    if not registrant or registrant.reg8n_status() == 'payment-required':
        raise Http403

    now = timezone.now()
    not_ready_yet = event.start_dt - now > timedelta(minutes=10)
    meeting_is_over = now > event.end_dt
    if not_ready_yet or meeting_is_over:
        if not_ready_yet:
            msg_string = _('Zoom meeting is not available yet, please try later.')
        elif meeting_is_over:
            msg_string = _('Zoom meeting is over.')
        messages.add_message(request, messages.WARNING, msg_string)
        return HttpResponseRedirect(reverse('event', args=[event.pk]))

    # Check in the registrant.
    # Moved "zoom_check_in" from the JavaScript code block in templates/events/include/zoom.js to here.
    # ZoomMtg.init({
    # ...
    # success: (success) => {
    #     '{% execute_method registrant "zoom_check_in" event %}'
    # },
    # The JavaScript code block above might look like the `execute_method` is called
    # after ZoomMtg.init runs successfully in the user's browser. However,
    # the template tag actually gets called when Django renders the template on the server,
    # before the content is sent to the user's browser. 
    # So, the code '{% execute_method registrant "zoom_check_in" event %}' makes no sense in there.
    registrant.zoom_check_in(event)
    return render_to_resp(request=request, template_name=template_name, context={
        'event': event,
        'registrant': registrant
    })


@is_enabled('events')
@login_required
def generate_zoom_credits(request, event_id):
    event = get_object_or_404(Event.objects.get_all(), pk=event_id)

    if not request.user.profile.is_superuser:
        raise Http403

    try:
        event.generate_zoom_credits()
        messages.add_message(request, messages.SUCCESS, _(f"Credits generated for {event.title}"))
        return redirect(event.review_credits_url())
    except Exception as e:
        messages.add_message(request, messages.ERROR, _(e.args[0]))

    return redirect(event.get_absolute_url())


@is_enabled('events')
def details(request, id=None, private_slug='', template_name="events/view.html"):
    if not id and not private_slug:
        return HttpResponseRedirect(reverse('event.month'))

    event = get_object_or_404(Event.objects.get_all(), pk=id)
    if settings.USE_TZ:
        if event.timezone and event.timezone.key != settings.TIME_ZONE:
            timezone.activate(event.timezone)

    days = []
    if not event.on_weekend:
        days = get_active_days(event)

    if event.is_private(private_slug):
        pass
    else:
        if not has_view_perm(request.user, 'events.view_event', event):
            raise Http403

    if event.registration_configuration:
        event.limit = event.get_limit()
    else:
        reg_conf = RegistrationConfiguration()
        reg_conf.save()
        event.registration_configuration = reg_conf
        event.save()

    event.spots_taken, event.spots_available = event.get_spots_status()

    EventLog.objects.log(instance=event)

    speakers = event.speaker_set.order_by('position', 'pk')
    organizers = event.organizer_set.all().order_by('pk') or None

    organizer = None
    if organizers:
        organizer = organizers[0]

    [sponsor] = event.sponsor_set.all().order_by('pk')[:1] or [None]

    event_ct = event.content_type()
    speaker_ct = ContentType.objects.get_for_model(Speaker)
    org_ct = ContentType.objects.get_for_model(Organizer)
    place_ct = ContentType.objects.get_for_model(Place)

    event_files = File.objects.filter(content_type=event_ct, object_id=event.id)
    speaker_files = File.objects.filter(content_type=speaker_ct, object_id__in=speakers)
    if organizer:
        organizer_files = File.objects.filter(content_type=org_ct, object_id=organizer.id)
    else:
        organizer_files = File.objects.none()
    place_files = File.objects.filter(content_type=place_ct, object_id=event.place_id)

    f_speakers = speakers.filter(featured=True)
    speakers_length = speakers.count()
    if f_speakers:
        speakers = f_speakers
    else:
        speakers = speakers[:1]

    registration = event.registration_configuration

    pricing = registration.get_available_pricings(request.user, is_strict=False)
    free_event = True
    if pricing:
        pricing = pricing.order_by('position', '-price')
        free_event = not bool([p for p in pricing if p.price > 0])
    can_view_attendees = event.can_view_registrants(request.user)

    my_registrants = None
    if request.user.is_authenticated:
        my_registrants = request.user.registrant_set.filter(
            registration__event=event).filter(cancel_dt__isnull=True)

    can_view_eventfiles = False
    if get_setting('module', 'events', 'enableassets'):
        if event.files.all().exists() and event.allow_view_eventfiles_by(request.user):
            can_view_eventfiles = True

    return_val = render_to_resp(request=request, template_name=template_name, context={
        'days': days,
        'event': event,
        'speakers': speakers,
        'speakers_length': speakers_length,
        'organizer': organizer,
        'sponsor': sponsor,
        'now': timezone.now(),
        'addons': event.addon_set.filter(status=True),
        'event_files': event_files,
        'speaker_files': speaker_files,
        'organizer_files': organizer_files,
        'place_files': place_files,
        'free_event': free_event,
        'can_view_attendees': can_view_attendees,
        'can_view_eventfiles': can_view_eventfiles,
        'is_admin': request.user.profile.is_superuser,
        'registrant_user': request.user if my_registrants and my_registrants[0].reg8n_status() != 'payment-required' else None,
        'my_registrants': my_registrants,
    })
    if settings.USE_TZ:
        if event.timezone and event.timezone.key != settings.TIME_ZONE:
            timezone.deactivate()
    return return_val


@is_enabled('events')
def speaker_list(request, event_id, template_name='events/speakers.html'):
    event = get_object_or_404(Event.objects.get_all(), pk=event_id)

    speakers = event.speaker_set.order_by('position', 'pk')

    return render_to_resp(request=request, template_name=template_name, context={
        'event': event,
        'speakers': speakers,
    })


@is_enabled('events')
def view_attendees(request, event_id, template_name='events/attendees.html'):
    event = get_object_or_404(Event, pk=event_id)

    if not event.can_view_registrants(request.user):
        raise Http403

    limit = event.get_limit()
    registration = event.registration_configuration

    pricing = registration.get_available_pricings(request.user, is_strict=False)
    pricing = pricing.order_by('position', '-price')

    reg_started = registration_has_started(event, pricing=pricing)
    reg_ended = registration_has_ended(event, pricing=pricing)
    earliest_time = registration_earliest_time(event, pricing=pricing)

    # spots taken
    if limit > 0:
        slots_taken, slots_available = event.get_spots_status()
    else:
        slots_taken, slots_available = (-1, -1)

    is_registrant = False
    # check if user has already registered
    if hasattr(request.user, 'registrant_set'):
        is_registrant = request.user.registrant_set.filter(registration__event=event).exists()

    return render_to_resp(request=request, template_name=template_name, context={
        'event': event,
        'registration': registration,
        'limit': limit,
        'slots_taken': slots_taken,
        'slots_available': slots_available,
        'reg_started': reg_started,
        'reg_ended': reg_ended,
        'earliest_time': earliest_time,
        'is_registrant': is_registrant,
    })


def month_redirect(request):
    return HttpResponseRedirect(reverse('event.month'))


@is_enabled('events')
def search(request, redirect=False, past=False, template_name="events/search.html"):
    """
    This page lists out all the upcoming events starting
    from today.  If a search index is available, this page
    also provides the option to search through events.
    """
    if redirect:
        return HttpResponseRedirect(reverse('events'))

    start_dt = timezone.now()
    end_dt = None
    form = EventSearchForm(request.GET or {'start_dt':start_dt.strftime('%Y-%m-%d')},
                           user=request.user)

    # Handle legacy tag links
    if form.is_valid():
        query = form.cleaned_data.get('q', None)
        if query and "tag:" in query:
            return HttpResponseRedirect("%s?q=%s&search_category=tags__icontains" %(reverse('event.search'), query.replace('tag:', '')))

    filters = get_query_filters(request.user, 'events.view_event')
    events = Event.objects.exclude_children().filter(filters).distinct()
    events = events.filter(enable_private_slug=False)
    if request.user.is_authenticated:
        events = events.select_related()

    event_type = ''
    event_place_type = None
    national_only = None
    state = None
    with_registration = None

    if form.is_valid():
        with_registration = form.cleaned_data.get('registration', None)
        event_type = form.cleaned_data.get('event_type', None)
        event_group = form.cleaned_data.get('event_group', None)
        event_place_type = form.cleaned_data.get('event_place_type', None)
        national_only = form.cleaned_data.get('national_only', None)
        state = form.cleaned_data.get('state', None)
        start_dt = form.cleaned_data.get('start_dt', None)
        end_dt = form.cleaned_data.get('end_dt', None)
        cat = form.cleaned_data.get('search_category', None)
        try:
            start_dt = datetime.strptime(start_dt, '%Y-%m-%d')
            if settings.USE_TZ:
                start_dt = timezone.make_aware(start_dt)
        except:
            start_dt = timezone.now()
        try:
            if settings.USE_TZ:
                end_dt = timezone.make_aware(datetime.strptime(end_dt, '%Y-%m-%d'))
            else:
                end_dt = datetime.strptime(end_dt, '%Y-%m-%d')
        except:
            end_dt = None

        if cat == 'priority':
            events = events.filter(**{cat : True })
        elif query and cat:
            events = events.filter(**{cat : query})

        if event_type:
            events = events.filter(type__slug=event_type)
        if event_group:
            events = events.filter(groups__id=event_group)

    if past:
        filter_op = 'lt'
        end_dt_filter_op = 'gte'
    else:
        filter_op = 'gte'
        end_dt_filter_op = 'lt'

    start_date_filter1 = {'start_dt__%s' %filter_op: start_dt}
    start_date_filter2 = {'end_dt__%s' % filter_op: start_dt }
    events = events.filter(Q(**start_date_filter1) | Q(**start_date_filter2))
    if end_dt:
        end_date_filter1 = {'start_dt__%s' % end_dt_filter_op: end_dt}
        end_date_filter2 = {'end_dt__%s' % end_dt_filter_op: end_dt }
        events = events.filter(Q(**end_date_filter1) | Q(**end_date_filter2))

    if event_place_type:
        if event_place_type == 'virtual':
            events = events.filter(place__virtual=True)
        else:
            events = events.filter(place__virtual=False)
    if national_only:
        events = events.filter(place__national=True)
    if state:
        events = events.filter(place__state=state)

    if past:
        events = events.order_by('-start_dt', '-priority')
    else:
        events = events.order_by('start_dt', '-priority')

    if with_registration:
        myevents = Event.objects.exclude_children().filter(
            registration__registrant__email=request.user.email,
            registration__registrant__cancel_dt=None)
        events = [event for event in events if event in myevents]

    EventLog.objects.log()

    if get_setting('module', 'events', 'gridview_for_listview'):
        base_template = 'events/base-wide.html'
        num_per_page = 25
    else:
        base_template = 'events/base.html'
        num_per_page = 10

    return render_to_resp(request=request, template_name=template_name, context={
        'events': events,
        'form': form,
        'now': timezone.now(),
        'past': past,
        'event_type': event_type,
        'start_dt': start_dt,
        'with_registration': with_registration,
        'base_template': base_template,
        'num_per_page': num_per_page
        })


@is_enabled('events')
@login_required
def templates_list(request, template_name="events/templates_list.html"):
    filters = get_query_filters(request.user, 'events.change_event')
    events = Event.objects.get_queryset_templates().filter(filters).distinct()

    return render_to_resp(request=request, template_name=template_name, context={
        'events': events,
        })

def icalendar(request):
    ics_str = ''
    existing_file_name = ''
    file_name, d = get_calendar_data()

    if request.user.is_authenticated:
        existing_file_name = 'ics-%s.ics' % (request.user.pk)

    absolute_directory = os.path.join(settings.MEDIA_ROOT, 'files/ics')
    if not os.path.exists(absolute_directory):
        os.makedirs(absolute_directory)

    if existing_file_name:
        file_path = os.path.join(absolute_directory, existing_file_name)
        # Check if ics file exists
        if os.path.isfile(file_path):
            ics = open(file_path, 'r+')
            ics_str = ics.read()
            ics.close()
    if not ics_str:
        ics_str = get_ics_defaults()
        ics_str += get_vevents(request.user, d)
        ics_str += "END:VCALENDAR\r\n"

    response = HttpResponse(ics_str)
    response['Content-Type'] = 'text/calendar'
    response['Content-Disposition'] = 'attachment; filename="%s"' % (file_name)
    return response


def icalendar_single(request, id, guid=''):
    reg8n_guid = guid
    reg8n_id = request.GET.get('reg8n_id')
    file_name, d = get_calendar_data()

    d.update({'reg8n_guid': reg8n_guid,
              'reg8n_id': reg8n_id})

    if not Event.objects.filter(pk=id).exists():
        raise Http404

    ics_str = get_ics_defaults()
    ics_str += get_ievent(request.user, d, id)
    ics_str += "END:VCALENDAR\r\n"

    response = HttpResponse(ics_str)
    response['Content-Type'] = 'text/calendar'
    response['Content-Disposition'] = 'attachment; filename="%s"' % (file_name)
    return response


@is_enabled('events')
def print_view(request, id, template_name="events/print-view.html"):
    event = get_object_or_404(Event, pk=id)

    if has_view_perm(request.user,'events.view_event',event):
        EventLog.objects.log(instance=event)

        return render_to_resp(request=request, template_name=template_name,
            context={'event': event})
    else:
        raise Http403


@is_enabled('events')
@login_required
def display_child_events(request, id, template_name="events/edit.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=id)
    redirect = 'event.review_credits' if event.use_credits_enabled else 'event.pricing_edit'

    if request.method == "POST":
        if "_save" in request.POST:
            return HttpResponseRedirect(reverse('event', args=[event.pk]))
        return HttpResponseRedirect(reverse(redirect, args=[event.pk]))

    return render_to_resp(request=request, template_name=template_name,
        context={
            'event': event,
            'is_admin': request.user.profile.is_superuser,
            'multi_event_forms': list(),
            'label': 'children'})


@is_enabled('events')
@login_required
def sub_event_check_in(request, parent_event_id, template_name="events/sub-events-check-in.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=parent_event_id)

    if not (has_perm(request.user, 'events.view_registrant') or \
            has_perm(request.user, 'events.change_event', event)):
        raise Http403

    return render_to_resp(request=request, template_name=template_name,
                          context={'parent': event, 'sub_events': event.sub_events_by_datetime})


@is_enabled('events')
@login_required
def sub_event_roster(request, event_id, export=False, template_name="events/registrants/sub-event-roster.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=event_id)

    if not (has_perm(request.user, 'events.view_registrant') or \
            has_perm(request.user, 'events.change_event', event)):
        raise Http403

    checked_in_or_out = request.GET.get('q', None)
    params = {
        'child_event_id': event_id,
        'registrant__cancel_dt__isnull': True
    }
    if checked_in_or_out:
        params['checked_in'] = checked_in_or_out == 'in'

    registrant_child_events = RegistrantChildEvent.objects.filter(**params)

    if export:
        response = StreamingHttpResponse(
        streaming_content=(iter_child_event_registrants(registrant_child_events)),
        content_type='text/csv',)
        response['Content-Disposition'] = f'attachment;filename=sub-event-{slugify(event.title)}-roster.csv'
        return response

    return render_to_resp(request=request, template_name=template_name,
                          context={'event': event, 'registrants': registrant_child_events})


@is_enabled('events')
@login_required
def review_credits(request, id, template_name="events/edit.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=id)
    if request.method == "POST":
        if "_save" in request.POST:
            return HttpResponseRedirect(reverse('event', args=[event.pk]))
        return HttpResponseRedirect(reverse('event.pricing_edit', args=[event.pk]))

    return render_to_resp(request=request, template_name=template_name,
        context={'event': event, 'multi_event_forms': list(), 'label': 'review_credits'})


@is_enabled('events')
@login_required
def edit(request, id, form_class=EventForm, template_name="events/edit.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=id)

    if not has_perm(request.user,'events.change_event', event):
        raise Http403

    if request.method == "POST":
        # On submit, redirect to credits if they are configurable. Otherwise, redirect to staff
        redirect_url = 'event.credits_edit' if event.can_configure_credits else 'event.staff_edit'

        eventform_params = {'edit_mode': True}
        form_event = form_class(request.POST, request.FILES, instance=event,
                                user=request.user, **eventform_params)

        if request.POST.get('repeat_of'):
            copy_from_id = request.POST.get('repeat_of')
            copy_from_event = Event.objects.get(id=copy_from_id)
            if event.repeat_of != copy_from_event:
                event = copy_event(copy_from_event, request.user, set_repeat_of=True, copy_to=event)

                EventLog.objects.log(instance=event)
                msg_string = 'Sucessfully copied Event: %s.<br />Edit this event now.' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                return redirect('event.edit', id=event.id)

        form_attendees = DisplayAttendeesForm(request.POST)
        post_data = request.POST
        if 'apply_changes_to' not in post_data:
            post_data = {'apply_changes_to':'self'}
        form_apply_recurring = ApplyRecurringChangesForm(post_data)

        forms = [form_event, form_apply_recurring, form_attendees]
        if all([form.is_valid() for form in forms]):
            apply_changes_to = form_apply_recurring.cleaned_data.get('apply_changes_to')
            display_registrants = form_attendees.cleaned_data.get('display_event_registrants')
            display_registrants_to = form_attendees.cleaned_data.get('display_registrants_to')

            f = form_event.cleaned_data['photo_upload']
            if f:
                image = EventPhoto()
                image.content_type = ContentType.objects.get_for_model(event.__class__)
                image.creator = request.user
                image.creator_username = request.user.username
                image.owner = request.user
                image.owner_username = request.user.username
                filename = "%s" % (f.name)
                f.file.seek(0)
                image.file.save(filename, f)

            event = form_event.save(commit=False)
            event.display_event_registrants = display_registrants
            event.display_registrants_to = display_registrants_to
            if f:
                event.image = image

            # update all permissions and save the model
            event = update_perms_and_save(request, form_event, event)
            form_event.save_m2m()
            event.set_primary_group()

            EventLog.objects.log(instance=event)

            if apply_changes_to == 'self':
                msg_string = 'Successfully updated %s' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                if "_save" in request.POST:
                    return HttpResponseRedirect(reverse('event', args=[event.pk]))
                return HttpResponseRedirect(reverse(redirect_url, args=[event.pk]))
            else:
                eventform_params2 = {'edit_mode': True, 'recurring_mode': True}
                recurring_events = event.recurring_event.event_set.exclude(pk=event.pk)
                if apply_changes_to == 'rest':
                    recurring_events = recurring_events.filter(start_dt__gte=event.start_dt)

                for cur_event in recurring_events:
                    form_event2 = form_class(request.POST, request.FILES, instance=cur_event,
                                             user=request.user, **eventform_params2)
                    if form_event2.is_valid():
                        cur_event = form_event2.save(commit=False)
                        cur_event.display_event_registrants = display_registrants
                        cur_event.display_registrants_to = display_registrants_to
                        if f:
                            cur_event.image = image
                        else:
                            cur_event.image = event.image

                        # update all permissions and save the model
                        cur_event = update_perms_and_save(request, form_event2, cur_event)
                msg_string = 'Successfully updated the recurring events for %s' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                if "_save" in request.POST:
                    return HttpResponseRedirect(reverse('event.recurring', args=[event.pk]))
                return HttpResponseRedirect(reverse(redirect_url, args=[event.pk]))
    else:
        eventform_params = {'edit_mode': True}
        form_event = form_class(instance=event, user=request.user, **eventform_params)
        form_attendees = DisplayAttendeesForm(
            initial={
                'display_event_registrants':event.display_event_registrants,
                'display_registrants_to':event.display_registrants_to,
            }
        )
        form_apply_recurring = ApplyRecurringChangesForm()

    multi_event_forms = [form_event, form_attendees]
    if event.is_recurring_event:
        multi_event_forms = multi_event_forms + [form_apply_recurring]

    # response
    return render_to_resp(request=request, template_name=template_name,
        context={'event': event, 'multi_event_forms': multi_event_forms, 'label': "overview"})


@is_enabled('events')
@login_required
def credits_edit(request, id, form_class=EventCreditForm, template_name="events/edit.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=id)
    credit_forms = dict()
    redirect_url = 'event.staff_edit'

    if not has_perm(request.user,'events.change_event', event):
        raise Http403

    if request.method == "POST":
        post_data = request.POST
        if 'apply_changes_to' not in post_data:
            post_data = {'apply_changes_to':'self'}
        form_apply_recurring = ApplyRecurringChangesForm(post_data)
        apply_changes_to = 'self'
        if form_apply_recurring.is_valid():
            apply_changes_to = form_apply_recurring.cleaned_data.get('apply_changes_to')

        form_names = {f"{key.split('-')[0]}" for key in request.POST if key.startswith('form_')}

        forms = list()
        for form_name in form_names:
            forms.append(EventCreditForm(request.POST, prefix=form_name))

        if not all([form.is_valid() for form in forms]):
            messages.add_message(request, messages.ERROR, forms[0].errors)

        for form in forms:
            try:
                form.save(apply_changes_to)
            except Exception as e:
                messages.set_level(request, messages.ERROR)
                messages.add_message(request, messages.ERROR, e.args[0])
                redirect_url = 'event.credits_edit'

        sync_credits = request.POST.get('sync_credits', False)
        if sync_credits:
            event.sync_credits()

        msg_string = 'Successfully updated %s' % str(event)
        messages.add_message(request, messages.SUCCESS, _(msg_string))

        if "_save" in request.POST:
            return HttpResponseRedirect(reverse('event', args=[event.pk]))
        return HttpResponseRedirect(reverse(redirect_url, args=[event.pk]))

    for category in CEUCategory.objects.all():
        parent = category.parent

        # If there's a parent, this is a subcategory, set up an EventCredit form
        if parent:
            if parent.name not in credit_forms:
                credit_forms[parent.name] = list()

            credit_forms[parent.name].append(
                EventCreditForm.pre_populate_form(event, category, prefix=f"form_{category.pk}")
            )

    credit_forms = OrderedDict(sorted(credit_forms.items()))
    form_apply_recurring = ApplyRecurringChangesForm()
    multi_event_forms = [form_apply_recurring] if event.is_recurring_event else list()

    return render_to_resp(request=request, template_name=template_name,
        context={
            'event': event,
            'user': request.user,
            'credit_forms': credit_forms,
            'multi_event_forms': multi_event_forms,
            'label': "credits"})


@is_enabled('events')
@login_required
def location_edit(request, id, form_class=PlaceForm, template_name="events/edit.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=id)

    if not has_perm(request.user,'events.change_event', event):
        raise Http403

    if request.method == "POST":
        form_place = form_class(request.POST, instance=event.place, prefix='place')
        post_data = request.POST
        if 'apply_changes_to' not in post_data:
            post_data = {'apply_changes_to':'self'}
        form_apply_recurring = ApplyRecurringChangesForm(post_data)

        forms = [form_place, form_apply_recurring]
        if all([form.is_valid() for form in forms]):
            apply_changes_to = form_apply_recurring.cleaned_data.get('apply_changes_to')

            place = form_place.save(commit=False)
            EventLog.objects.log(instance=event)

            if apply_changes_to == 'self':
                if place.id and place.event_set.count() > 1 and (place._original_name != place.name):
                    # Create a new place
                    place.pk = None
                place.save()
                event.place = place
                event.save(log=False)
                msg_string = 'Successfully updated %s' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                if "_save" in request.POST:
                    return HttpResponseRedirect(reverse('event', args=[event.pk]))
                return HttpResponseRedirect(reverse('event.organizer_edit', args=[event.pk]))
            else:
                recurring_events = event.recurring_event.event_set.all()
                if apply_changes_to == 'rest':
                    recurring_events = recurring_events.filter(start_dt__gte=event.start_dt)
                    # Check if place is associated to a previous event
                    place_in_past_events = place.event_set.filter(start_dt__lt=event.start_dt,
                                                  recurring_event=event.recurring_event
                                                  ).exists()

                    if (place._original_name != place.name) and place_in_past_events:
                        place.pk = None

                place.save()
                for cur_event in recurring_events:
                    cur_event.place = place
                    cur_event.save(log=False)
                msg_string = 'Successfully updated the recurring events for %s' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                if "_save" in request.POST:
                    return HttpResponseRedirect(reverse('event.recurring', args=[event.pk]))
                return HttpResponseRedirect(reverse('event.organizer_edit', args=[event.pk]))
    else:
        form_place = form_class(instance=event.place, prefix='place')
        form_apply_recurring = ApplyRecurringChangesForm()

    multi_event_forms = [form_place]
    if event.is_recurring_event:
        multi_event_forms = multi_event_forms + [form_apply_recurring]

    # response
    return render_to_resp(request=request, template_name=template_name,
        context={
            'event': event,
            'use_zoom_integration': get_setting("module", "events", "enable_zoom"),
            'multi_event_forms': multi_event_forms,
            'label': "location"
        })



@is_enabled('events')
@login_required
def staff_edit(request, id, form_class=StaffForm, template_name="events/edit.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=id)

    if not has_perm(request.user,'events.change_event', event):
        raise Http403

    StaffFormSet = modelformset_factory(
        EventStaff,
        formset=BaseModelFormSet,
        form=form_class,
        extra=1,
        can_delete=True,
    )

    if request.method == "POST":
        form_staff = StaffFormSet(
            request.POST,
            queryset=event.eventstaff_set.all(),
            prefix='staff'
        )
        post_data = request.POST
        if 'apply_changes_to' not in post_data:
            post_data = {'apply_changes_to':'self'}
        form_apply_recurring = ApplyRecurringChangesForm(post_data)

        forms = [form_staff, form_apply_recurring]
        if all([form.is_valid() for form in forms]):
            apply_changes_to = form_apply_recurring.cleaned_data.get('apply_changes_to')

            staff = form_staff.save(commit=False)
            EventLog.objects.log(instance=event)

            if apply_changes_to == 'self':
                for staff_member in staff:
                    staff_member.save()
                    staff_member.event.add(event)

                # Only delete when staff has no more events associated to it
                for del_staff in form_staff.deleted_objects:
                    del_staff.event.remove(event)
                    if not del_staff.event.count():
                        del_staff.delete()
                msg_string = 'Successfully updated %s' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                redirect_url = reverse('event', args=[event.pk])
            else:
                recurring_events = event.recurring_event.event_set.all()
                if apply_changes_to == 'rest':
                    recurring_events = recurring_events.filter(start_dt__gte=event.start_dt)

                for staff_member in staff:
                    staff_member.save()
                    staff_member.event.set(recurring_events)

                # Only delete when speaker has no more events associated to it
                if form_staff.deleted_objects:
                    for recur_event in recurring_events:
                        for del_staff in form_staff.deleted_objects:
                            try:
                                del_staff.event.remove(recur_event)
                            except ValueError:
                                pass
                            if not del_staff.event.count():
                                del_staff.delete()
                msg_string = 'Successfully updated the recurring events for %s' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                redirect_url = reverse('event.recurring', args=[event.pk])

            if "_save" in request.POST:
                return HttpResponseRedirect(redirect_url)
            return HttpResponseRedirect(reverse('event.location_edit', args=[event.pk]))
    else:
        form_staff = StaffFormSet(
            queryset=event.eventstaff_set.all(),
            prefix='staff',
            auto_id='staff_formset'
        )
        form_staff.label = "Staff"
        form_apply_recurring = ApplyRecurringChangesForm()

    multi_event_forms = [form_staff]
    if event.is_recurring_event:
        multi_event_forms = multi_event_forms + [form_apply_recurring]

    # response
    return render_to_resp(request=request, template_name=template_name,
        context={'event': event, 'multi_event_forms': multi_event_forms, 'label': "staff"})


@is_enabled('events')
@login_required
def organizer_edit(request, id, form_class=OrganizerForm, template_name="events/edit.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=id)

    if not has_perm(request.user,'events.change_event', event):
        raise Http403

    # tried get_or_create(); but get a keyword argument :(
    try: # look for an organizer
        organizer = event.organizer_set.all()[0]
    except: # else: create an organizer
        organizer = Organizer()
        organizer.save()
        organizer.event.set([event])
        organizer.save()

    if request.method == "POST":
        form_organizer = form_class(request.POST, request.FILES, instance=organizer, prefix='organizer')
        post_data = request.POST
        if 'apply_changes_to' not in post_data:
            post_data = {'apply_changes_to':'self'}
        form_apply_recurring = ApplyRecurringChangesForm(post_data)

        forms = [form_organizer, form_apply_recurring]
        if all([form.is_valid() for form in forms]):
            apply_changes_to = form_apply_recurring.cleaned_data.get('apply_changes_to')

            organizer = form_organizer.save(commit=False)
            logo = form_organizer.cleaned_data['image_upload']
            if logo:
                organizer.upload(logo, request.user, event)

            EventLog.objects.log(instance=event)

            if apply_changes_to == 'self':
                if organizer.event.count() > 1 and (organizer._original_name != organizer.name):
                    # Remove event from organizer
                    organizer.event.remove(event)
                    # Create a new organizer
                    organizer.pk = None
                organizer.save()
                # Readd event to organizer
                organizer.event.add(event)
                msg_string = 'Successfully updated %s' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                if "_save" in request.POST:
                    return HttpResponseRedirect(reverse('event', args=[event.pk]))
                return HttpResponseRedirect(reverse('event.sponsor_edit', args=[event.pk]))
            else:
                recurring_events = event.recurring_event.event_set.all()
                if apply_changes_to == 'rest':
                    recurring_events = recurring_events.filter(start_dt__gte=event.start_dt)
                    # Check if organizer is associated to a previous event
                    organizer_in_past_events = organizer.event.filter(
                                                 start_dt__lt=event.start_dt,
                                                  recurring_event=event.recurring_event
                                                  ).exists()

                    if (organizer._original_name != organizer.name) and organizer_in_past_events:
                        organizer.pk = None


                organizer.save()
                for cur_event in recurring_events:
                    # Remove previous organizer from event
                    for org in cur_event.organizer_set.all():
                        org.event.remove(cur_event)
                    # Add new organizer
                    organizer.event.add(cur_event)
                msg_string = 'Successfully updated the recurring events for %s' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                if "_save" in request.POST:
                    return HttpResponseRedirect(reverse('event.recurring', args=[event.pk]))
                return HttpResponseRedirect(reverse('event.sponsor_edit', args=[event.pk]))
    else:
        form_organizer = form_class(instance=organizer, prefix='organizer')
        form_apply_recurring = ApplyRecurringChangesForm()

    multi_event_forms = [form_organizer]
    if event.is_recurring_event:
        multi_event_forms = multi_event_forms + [form_apply_recurring]

    # response
    return render_to_resp(request=request, template_name=template_name,
        context={'event': event, 'multi_event_forms': multi_event_forms, 'label': "organizer"})


@is_enabled('events')
@login_required
def sponsor_edit(request, id, form_class=SponsorForm, template_name="events/edit.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=id)

    if not has_perm(request.user,'events.change_event', event):
        raise Http403

    [sponsor] = event.sponsor_set.all()[:1] or [None]
    if not sponsor:
        sponsor = Sponsor.objects.create()
        sponsor.event.add(event)
        sponsor.save()

    if request.method == "POST":
        form_sponsor = form_class(request.POST, request.FILES, instance=sponsor, prefix='sponsor')
        post_data = request.POST
        if 'apply_changes_to' not in post_data:
            post_data = {'apply_changes_to':'self'}
        form_apply_recurring = ApplyRecurringChangesForm(post_data)

        forms = [form_sponsor, form_apply_recurring]
        if all([form.is_valid() for form in forms]):
            apply_changes_to = form_apply_recurring.cleaned_data.get('apply_changes_to')

            sponsor = form_sponsor.save(commit=False)
            logo = form_sponsor.cleaned_data['image_upload']
            if logo:
                sponsor.upload(logo, request.user, event)

            EventLog.objects.log(instance=event)

            if apply_changes_to == 'self':
                if sponsor.event.count() > 1:
                    # Remove event from sponsor
                    sponsor.event.remove(event)
                    # Create a new sponsor
                    sponsor.pk = None
                sponsor.save()
                # Readd event to sponsor
                sponsor.event.add(event)
                msg_string = 'Successfully updated %s' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                if "_save" in request.POST:
                    return HttpResponseRedirect(reverse('event', args=[event.pk]))
                return HttpResponseRedirect(reverse('event.speaker_edit', args=[event.pk]))
            else:
                recurring_events = event.recurring_event.event_set.all()
                if apply_changes_to == 'rest':
                    recurring_events = recurring_events.filter(start_dt__gte=event.start_dt)
                sponsor.save()
                for cur_event in recurring_events:
                    # Remove previous sponsor from event
                    for my_sponsor in cur_event.sponsor_set.all():
                        my_sponsor.event.remove(cur_event)
                    # Add new sponsor
                    sponsor.event.add(cur_event)
                msg_string = 'Successfully updated the recurring events for %s' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                if "_save" in request.POST:
                    return HttpResponseRedirect(reverse('event.recurring', args=[event.pk]))
                return HttpResponseRedirect(reverse('event.speaker_edit', args=[event.pk]))
    else:
        form_sponsor = form_class(instance=sponsor, prefix='sponsor')
        form_apply_recurring = ApplyRecurringChangesForm()

    multi_event_forms = [form_sponsor]
    if event.is_recurring_event:
        multi_event_forms = multi_event_forms + [form_apply_recurring]

    # response
    return render_to_resp(request=request, template_name=template_name,
        context={'event': event, 'multi_event_forms': multi_event_forms, 'label': "sponsor"})


@is_enabled('events')
@login_required
def speaker_edit(request, id, form_class=SpeakerForm, template_name="events/edit.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=id)

    if not has_perm(request.user,'events.change_event', event):
        raise Http403

    SpeakerFormSet = modelformset_factory(
        Speaker,
        formset=SpeakerBaseFormSet,
        form=form_class,
        extra=1,
        can_delete=True
    )

    if request.method == "POST":
        form_speaker = SpeakerFormSet(
            request.POST, request.FILES,
            queryset=event.speaker_set.all(), prefix='speaker'
        )
        post_data = request.POST
        if 'apply_changes_to' not in post_data:
            post_data = {'apply_changes_to':'self'}
        form_apply_recurring = ApplyRecurringChangesForm(post_data)

        forms = [form_speaker, form_apply_recurring]
        if all([form.is_valid() for form in forms]):
            apply_changes_to = form_apply_recurring.cleaned_data.get('apply_changes_to')

            speakers = form_speaker.save(commit=False)
            EventLog.objects.log(instance=event)

            if apply_changes_to == 'self':
                for speaker in speakers:
                    if (speaker.pk and (speaker.event.count() > 1) and
                        (speaker._original_name != speaker.name)):
                        # Remove the event from previous speaker
                        speaker.event.remove(event)
                        # Create new speaker
                        speaker.pk = None
                    speaker.save()
                    speaker.event.add(event)

                # Only delete when speaker has no more events associated to it
                for del_speaker in form_speaker.deleted_objects:
                    del_speaker.event.remove(event)
                    if not del_speaker.event.count():
                        del_speaker.delete()
                msg_string = 'Successfully updated %s' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                redirect_url = reverse('event', args=[event.pk])
            else:
                recurring_events = event.recurring_event.event_set.all()
                if apply_changes_to == 'rest':
                    recurring_events = recurring_events.filter(start_dt__gte=event.start_dt)

                for speaker in speakers:
                    if speaker.pk and (speaker._original_name != speaker.name):
                        # Check if speaker is associated to a previous event
                        if speaker.event.filter(
                                                start_dt__lt=event.start_dt,
                                                recurring_event=event.recurring_event
                                                  ).exists():
#                             # Remove the events from previous speaker
#                             for recur_event in recurring_events:
#                                 speaker.event.remove(recur_event)
                            speaker.pk = None
                    speaker.save()
                    speaker.event.set(recurring_events)

                speaker_ids = [speaker.pk for speaker in speakers]
                for recur_event in recurring_events:
                    # remove other speakers that previously associated to some of the occurrences
                    # but are not being added/edited
                    speakers_to_remove = recur_event.speaker_set.exclude(id__in=speaker_ids)
                    if speakers_to_remove:
                        for speaker in speakers_to_remove:
                            speaker.event.remove(recur_event)

                # Only delete when speaker has no more events associated to it
                if form_speaker.deleted_objects:
                    for recur_event in recurring_events:
                        for del_speaker in form_speaker.deleted_objects:
                            try:
                                del_speaker.event.remove(recur_event)
                            except ValueError:
                                pass
                            if not del_speaker.event.count():
                                del_speaker.delete()
                msg_string = 'Successfully updated the recurring events for %s' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                redirect_url = reverse('event.recurring', args=[event.pk])

            # make dict (i.e. speaker_bind); bind speaker with speaker image
            pattern = re.compile(r'speaker-\d+-name')
            speaker_keys = list(set(re.findall(pattern, ' '.join(request.POST))))
            speaker_bind = {}
            for speaker_key in speaker_keys:  # loop through speaker form items
                speaker_name = request.POST.get(speaker_key)
                if speaker_name:  # if speaker name found in request
                    speaker_file = request.FILES.get(speaker_key.replace('name','file'))
                    if speaker_file:  # if speaker file found in request
                        # e.g. speaker_bind['eloy zuniga'] = <file>
                        speaker_bind[speaker_name] = speaker_file

            for speaker in speakers:
                assign_files_perms(speaker)

                # match speaker w/ speaker image
                binary_files = []
                if speaker.name in speaker_bind:
                    binary_files = [speaker_bind[speaker.name]]
                files = File.objects.save_files_for_instance(request, speaker, files=binary_files)

                for f in files:
                    f.allow_anonymous_view = event.allow_anonymous_view
                    f.allow_user_view = event.allow_user_view
                    f.allow_member_view = event.allow_member_view
                    f.save()

            if "_save" in request.POST:
                return HttpResponseRedirect(redirect_url)
            return HttpResponseRedirect(reverse('event.regconf_edit', args=[event.pk]))
    else:
        form_speaker = SpeakerFormSet(
            queryset=event.speaker_set.all(),
            prefix='speaker', auto_id='speaker_formset'
        )
        form_speaker.label = "Speaker(s)"
        form_apply_recurring = ApplyRecurringChangesForm()

    multi_event_forms = [form_speaker]
    if event.is_recurring_event:
        multi_event_forms = multi_event_forms + [form_apply_recurring]

    # response
    return render_to_resp(request=request, template_name=template_name,
        context={'event': event, 'multi_event_forms': multi_event_forms, 'label': "speakers"})


@is_enabled('events')
@login_required
def regconf_edit(request, id, form_class=Reg8nEditForm, template_name="events/edit.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=id)
    redirect = 'event.display_child_events' if event.has_child_events else 'event.pricing_edit'

    if not has_perm(request.user,'events.change_event', event):
        raise Http403

    reg_form_queryset = get_ACRF_queryset(event)

    if request.method == "POST":
        form_regconf = form_class(
            request.POST, instance=event.registration_configuration,
            reg_form_queryset=reg_form_queryset, prefix='regconf'
        )
        post_data = request.POST
        if 'apply_changes_to' not in post_data:
            post_data = {'apply_changes_to':'self'}
        form_apply_recurring = ApplyRecurringChangesForm(post_data)

        forms = [form_regconf, form_apply_recurring]
        if all([form.is_valid() for form in forms]):
            apply_changes_to = form_apply_recurring.cleaned_data.get('apply_changes_to')

            regconf = form_regconf.save()
            (use_custom_reg_form,
             reg_form_id,
             bind_reg_form_to_conf_only
            ) = form_regconf.cleaned_data.get('use_custom_reg').split(',')
            if not (use_custom_reg_form == '1' and bind_reg_form_to_conf_only == '1'):
                if regconf.reg_form:
                    regconf.reg_form = None
                    regconf.save()

            EventLog.objects.log(instance=event)

            if apply_changes_to == 'self':
                msg_string = 'Successfully updated %s' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                if "_save" in request.POST:
                    return HttpResponseRedirect(reverse('event', args=[event.pk]))
                return HttpResponseRedirect(reverse(redirect, args=[event.pk]))
            else:
                recurring_events = event.recurring_event.event_set.exclude(pk=event.pk)
                if apply_changes_to == 'rest':
                    recurring_events = recurring_events.filter(start_dt__gte=event.start_dt)

                for cur_event in recurring_events:
                    form_regconf2 = form_class(
                        request.POST, instance=cur_event.registration_configuration,
                        reg_form_queryset=reg_form_queryset, recurring_edit=True, prefix='regconf'
                    )
                    if form_regconf2.is_valid():
                        regconf = form_regconf2.save()
                msg_string = 'Successfully updated the recurring events for %s' % str(event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                if "_save" in request.POST:
                    return HttpResponseRedirect(reverse('event.recurring', args=[event.pk]))
                return HttpResponseRedirect(reverse(redirect, args=[event.pk]))
    else:
        form_regconf = Reg8nEditForm(
            instance=event.registration_configuration,
            reg_form_queryset=reg_form_queryset,
            prefix='regconf'
        )
        form_apply_recurring = ApplyRecurringChangesForm()

    multi_event_forms = [form_regconf]
    if event.is_recurring_event:
        multi_event_forms = multi_event_forms + [form_apply_recurring]

    # response
    return render_to_resp(request=request, template_name=template_name,
        context={'event': event, 'multi_event_forms': multi_event_forms, 'label': "regconf"})


@is_enabled('events')
@login_required
def pricing_edit(request, id, form_class=Reg8nConfPricingForm, template_name="events/edit.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=id)
    reg_conf = event.registration_configuration
    if not has_perm(request.user,'events.change_event', event):
        raise Http403

    reg_form_queryset = get_ACRF_queryset(event)
    pricing_reg_form_required = (reg_conf.use_custom_reg_form and
                                 not reg_conf.bind_reg_form_to_conf_only)
    regconfpricing_params = {'user': request.user,
                             'reg_form_queryset': reg_form_queryset,
                             'reg_form_required': pricing_reg_form_required}

    if reg_conf and reg_conf.regconfpricing_set.all():
        extra = 0
    else:
        extra = 1

    RegConfPricingSet = modelformset_factory(
        RegConfPricing,
        formset=RegConfPricingBaseModelFormSet,
        form=form_class,
        extra=extra,
        can_delete=True
    )

    if request.method == "POST":
        form_regconfpricing = RegConfPricingSet(
            request.POST,
            queryset=RegConfPricing.objects.filter(
                reg_conf=reg_conf,
                status=True,
            ), prefix='regconfpricing', **regconfpricing_params
        )
        post_data = request.POST
        if 'apply_changes_to' not in post_data:
            post_data = {'apply_changes_to':'self'}
        form_apply_recurring = ApplyRecurringChangesForm(post_data)

        if form_regconfpricing.is_valid() and form_apply_recurring.is_valid():
            apply_changes_to = form_apply_recurring.cleaned_data.get('apply_changes_to')

            regconf_pricing = form_regconfpricing.save()
            EventLog.objects.log(instance=event)

            if apply_changes_to == 'self':
                for regconf_price in regconf_pricing:
                    regconf_price.reg_conf = reg_conf
                    if not pricing_reg_form_required:
                        regconf_price.reg_form = None
                    regconf_price.save()

                msg_string = 'Successfully updated %s' % str(event)
                if get_setting('module', 'events', 'enableassets') and "_save" not in request.POST:
                    redirect_url = reverse('event.file_add', args=[event.pk])
                else:
                    redirect_url = reverse('event', args=[event.pk])
            else:
                recurring_events = event.recurring_event.event_set.all()
                if apply_changes_to == 'rest':
                    recurring_events = recurring_events.filter(start_dt__gte=event.start_dt)

                for e in recurring_events:
                    e_reg_conf = e.registration_configuration
                    if e.id != event.id:
                        # delete old pricings associated to this event e
                        RegConfPricing.objects.filter(reg_conf=e_reg_conf).delete()
                    for regconf_price in regconf_pricing:
                        e_regconf_price = deepcopy(regconf_price)
                        e_regconf_price.reg_conf = e_reg_conf
                        if e.id != event.id:
                            e_regconf_price.pk = None
                            # calculate the start_dt and end_dt for this pricing
                            time_diff = e.start_dt.date() - event.start_dt.date()
                            e_regconf_price.start_dt += time_diff
                            e_regconf_price.end_dt += time_diff

                        e_regconf_price.save()
                msg_string = 'Successfully updated the recurring events for %s' % str(event)
                redirect_url = reverse('event.recurring', args=[event.pk])
            messages.add_message(request, messages.SUCCESS, _(msg_string))
            return HttpResponseRedirect(redirect_url)

    else:
        form_regconfpricing = RegConfPricingSet(
            queryset=RegConfPricing.objects.filter(
                reg_conf=event.registration_configuration,
                status=True,
            ), prefix='regconfpricing', auto_id='regconfpricing_formset',
            **regconfpricing_params
        )
        form_regconfpricing.label = _("Pricing(s)")
        form_apply_recurring = ApplyRecurringChangesForm()

    multi_event_forms = [form_regconfpricing]
    if event.is_recurring_event:
        multi_event_forms = multi_event_forms + [form_apply_recurring]

    # response
    return render_to_resp(request=request, template_name=template_name,
        context={'event': event, 'multi_event_forms': multi_event_forms, 'label': "pricing"})


@is_enabled('events')
@login_required
def event_files_display(request, event_id, template_name="events/files/display.html"):
    """A list of files and this event."""
    if not get_setting('module', 'events', 'enableassets'):
        raise Http404

    event = get_object_or_404(Event.objects.get_all(), pk=event_id)
    # check permission
    if not event.allow_view_eventfiles_by(request.user):
        raise Http403

    event_files = event.files.all()
    if not request.user.is_superuser:
        event_files = event_files.filter(status_detail='active')

    form = EventFileSearchForm(request.GET, user=request.user)
    if form.is_valid():
        file_type = form.cleaned_data.get('file_type', None)
        query = form.cleaned_data.get('q', None)
        tag = form.cleaned_data.get('tag', None)
        if file_type:
            event_files = event_files.filter(file_type=file_type)
        if query:
            if "tag:" in query:
                tag = query.replace('tag:', '')
                event_files = event_files.filter(tags__icontains=tag)
            else:
                event_files = event_files.filter(name__icontains=query)
        if tag:
            event_files = event_files.filter(tags__icontains=tag)
    else:
        event_files = event_files.none()

    event_files = event_files.order_by('-update_dt')

    return render_to_resp(request=request,
                          template_name=template_name,
                          context={'event': event,
                                   'event_files': event_files,
                                   'form' : form,})


@is_enabled('events')
@login_required
def event_file_add(request, event_id, form_class=EventFileForm, template_name="events/edit.html"):
    """Add an event file"""
    if not get_setting('module', 'events', 'enableassets'):
        raise Http404

    event = get_object_or_404(Event.objects.get_all(), pk=event_id)
    # check permission
    if not has_perm(request.user, 'events.add_eventfile'):
        raise Http403

    if request.method == "POST":
        event_file_form = form_class(request.POST, request.FILES, user=request.user)
        if event_file_form.is_valid():
            event_file = event_file_form.save(commit=False)
            event_file.event = event

            # set up the user information
            event_file.creator = request.user
            event_file.creator_username = request.user.username
            event_file.owner = request.user
            event_file.owner_username = request.user.username
            event_file.save()

            msg_string = _(f'Successfully added file {event_file.name}')
            messages.add_message(request, messages.SUCCESS, msg_string)

            EventLog.objects.log(instance=event_file)


            return HttpResponseRedirect(reverse('event', args=[event.pk]))
    else:
        event_file_form = form_class(user=request.user)

    multi_event_forms = [event_file_form]
    return render_to_resp(
        request=request, template_name=template_name, context={
            'event': event,
            'event_file_form': event_file_form,
            'multi_event_forms': multi_event_forms,
            'label': "file_add"
        })


@is_enabled('events')
@login_required
def event_file_edit(request, event_file_id, form_class=EventFileForm, template_name="events/files/edit.html"):
    event_file = get_object_or_404(EventFile, pk=event_file_id)
    # check permission
    if not has_perm(request.user, 'events.change_eventfile'):
        raise Http403

    if request.method == "POST":
        event_file_form = form_class(request.POST, request.FILES, instance=event_file, user=request.user)
        if event_file_form.is_valid():
            event_file = event_file_form.save(commit=False)

            # set up the user information
            event_file.owner = request.user
            event_file.owner_username = request.user.username
            event_file.save()

            msg_string = _(f'Successfully edited file {event_file.name}')
            messages.add_message(request, messages.SUCCESS, msg_string)

            EventLog.objects.log(instance=event_file)


            return HttpResponseRedirect(reverse('event.files_display', args=[event_file.event.pk]))
    else:
        event_file_form = form_class(instance=event_file, user=request.user)

    return render_to_resp(
        request=request, template_name=template_name, context={
            'event_file': event_file,
            'event_file_form': event_file_form
        })


@is_enabled('events')
@login_required
def event_file_view(request, event_file_id, download=False):
    """View an event file."""
    event_file = get_object_or_404(EventFile, pk=event_file_id)

    # check permissions
    if not event_file.allow_view_by(request.user):
        raise Http403

    # comment it out for now
    # if hasattr(settings, 'USE_S3_STORAGE') and settings.USE_S3_STORAGE:
    #     return HttpResponseRedirect(event_file.file.url)

    mime_type = event_file.mime_type()

    # get file binary
    try:
        data = event_file.file.read()
        event_file.file.close()
    except OSError:  # no such file or directory
        raise Http404

    if mime_type:
        response = HttpResponse(data, content_type=mime_type)
    else:
        raise Http404

    EventLog.objects.log()

    if download:
        response['Content-Disposition'] = f'attachment; filename="{event_file.basename()}"'
    else:
        response['Content-Disposition'] = f'inline; filename="{event_file.basename()}"'
    return response


@is_enabled('events')
@csrf_protect
@login_required
def event_file_delete(request, event_file_id):
    """
    Delete an event file.
    """
    event_file = get_object_or_404(EventFile, pk=event_file_id)
    event_id = event_file.event.id

    if not has_perm(request.user, 'events.delete_eventfile'):
        raise Http403

    if request.method in ["POST"]:
        # log an event
        description = _(f'Deleted the event file {event_file.name} from event "{event_file.event.title}"')
        EventLog.objects.log(instance=event_file, description=description)

        msg_string = _(f'Successfully deleted the event file {event_file.name}')
        messages.add_message(request, messages.SUCCESS, msg_string)

        event_file.delete()

        if 'ajax' in request.POST:
            return HttpResponse('Ok')

    return HttpResponseRedirect(reverse('event.files_display', args=[event_id]))


@is_enabled('events')
@login_required
def event_files_search(request, template_name="events/files/search.html"):
    """
    This page lists out all event files from newest to oldest.
    """
    event_files = EventFile.objects.all()
    if not has_perm(request.user, 'events.view_eventfile'):
        # for regular users,
        # only show the files for the events that they registered for.
        event_ids = Registration.objects.filter(canceled=False,
                            invoice__balance__lte=0,
                            id__in=Registrant.objects.filter(
                            cancel_dt__isnull=True,
                            user_id=request.user.id
                            ).values_list('registration_id', flat=True)
            ).values_list('event_id', flat=True)
        if get_setting('module', 'events', 'accesssubeventsfiles'):
            # get access to files for all sub events if they are registered for the parent event
            sub_event_ids = Event.objects.filter(parent_id__in=event_ids
                                    ).values_list('id', flat=True)
        else:
            sub_event_ids = RegistrantChildEvent.objects.filter(
                                    registrant__user=request.user,
                                    registrant__cancel_dt__isnull=True,
                                    registrant__registration__invoice__balance__lte=0
                                    ).values_list('child_event_id', flat=True)
        event_files = event_files.filter(Q(event_id__in=event_ids) | Q(event_id__in=sub_event_ids))
        event_files = event_files.filter(status_detail='active')

    form = EventFileSearchForm(request.GET, user=request.user)
    if form.is_valid():
        file_type = form.cleaned_data.get('file_type', None)
        query = form.cleaned_data.get('q', None)
        tag = form.cleaned_data.get('tag', None)
        if file_type:
            event_files = event_files.filter(file_type=file_type)
        if query:
            if "tag:" in query:
                tag = query.replace('tag:', '')
                event_files = event_files.filter(tags__icontains=tag)
            else:
                event_files = event_files.filter(name__icontains=query)
        if tag:
            event_files = event_files.filter(tags__icontains=tag)
    else:
        event_files = event_files.none()

    event_files = event_files.order_by('-update_dt')

    EventLog.objects.log()

    return render_to_resp(
        request=request, template_name=template_name, context={
            'event_files': event_files,
            'form' : form,
        })



@is_enabled('events')
@login_required
def edit_meta(request, id, form_class=MetaForm, template_name="events/edit-meta.html"):
    # check permission
    event = get_object_or_404(Event, pk=id)
    if not has_perm(request.user,'events.change_event',event):
        raise Http403

    defaults = {
        'title': event.get_title(),
        'description': event.get_description(),
        'keywords': event.get_keywords(),
        'canonical_url': event.get_canonical_url(),
    }
    event.meta = MetaTags(**defaults)

    if request.method == "POST":
        form = form_class(request.POST, instance=event.meta)
        if form.is_valid():
            event.meta = form.save() # save meta
            event.save() # save relationship
            msg_string = 'Successfully updated meta for %s' % str(event)
            messages.add_message(request, messages.SUCCESS, _(msg_string))

            return HttpResponseRedirect(reverse('event', args=[event.pk]))
    else:
        form = form_class(instance=event.meta)

    return render_to_resp(request=request, template_name=template_name,
        context={'event': event, 'form':form})


@csrf_exempt
def get_place(request):
    if request.method == 'POST':
        place_id = request.POST.get('id', None)
        if place_id:
            try:
                place = Place.objects.get(pk=place_id)
                return HttpResponse(json.dumps(
                {
                    "error": False,
                    "message": "Get place success.",
                    "name": place.name,
                    "description": place.description,
                    "address": place.address,
                    "city": place.city,
                    "state": place.state,
                    "zip": place.zip,
                    "country": place.country,
                    "url": place.url,
                }), content_type="text/plain")
            except Place.DoesNotExist:
                return HttpResponse(json.dumps({
                    "error": True,
                    "message": "Place does not exist.",
                }), content_type="text/plain")

        return HttpResponse(json.dumps(
            {
                "error": True,
                "message": "No id provided.",
            }), content_type="text/plain")

    return HttpResponse('Requires POST method.')

@is_enabled('events')
@login_required
def get_child_events(request):
    """Get child events for a parent"""
    parent_id = request.GET.get('parent')
    event = get_object_or_404(Event, id=parent_id)

    child_events = event.child_events.filter(repeat_of__isnull=True)
    options = [{'value': x.pk, 'text': x.title} for x in child_events]
    default = [{'value': "", 'text': '---------'}]
    return JsonResponse(default + options, safe=False)

@is_enabled('events')
@login_required
def add(request, year=None, month=None, day=None, is_template=False, parent_event_id=None,
    form_class=EventForm, template_name="events/add.html"):
    """
    Add event page.  You can preset the start date of
    the event by traveling to the appropriate URL.
    """
    # custom reg_form queryset
    reg_form_queryset = get_ACRF_queryset()
    regconfpricing_params = {'user': request.user,
                             'reg_form_queryset': reg_form_queryset}

    SpeakerFormSet = modelformset_factory(
        Speaker,
        formset=SpeakerBaseFormSet,
        form=SpeakerForm,
        extra=1
    )
    RegConfPricingSet = modelformset_factory(
        RegConfPricing,
        formset=RegConfPricingBaseModelFormSet,
        form=Reg8nConfPricingForm,
        extra=1
    )
    form_sponsor = SponsorForm(request.POST or None, prefix='sponsor')

    if has_perm(request.user,'events.add_event'):
        if request.method == "POST":

            # single forms
            form_event = form_class(request.POST, request.FILES, user=request.user, is_template=is_template)

            if request.POST.get('repeat_of'):
                event = get_object_or_404(Event, id=request.POST.get('repeat_of'))
                if not has_perm(request.user, 'events.view_event', event):
                    raise Http403

                new_event = copy_event(event, request.user, set_repeat_of=True)

                EventLog.objects.log(instance=new_event)
                msg_string = 'Sucessfully copied Event: %s.<br />Edit the new event (set to <strong>private</strong>) below.' % str(new_event)
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                return redirect('event.edit', id=new_event.id)


            form_place = PlaceForm(request.POST, prefix='place')
            form_organizer = OrganizerForm(request.POST, prefix='organizer')
            form_regconf = Reg8nEditForm(request.POST, prefix='regconf',
                                         reg_form_queryset=reg_form_queryset,)
            form_attendees = DisplayAttendeesForm(request.POST)

            # form sets
            form_speaker = SpeakerFormSet(
                request.POST,
                request.FILES,
                queryset=Speaker.objects.none(),
                prefix='speaker'
            )

            conf_reg_form_required = False      # if reg_form is required on regconf
            pricing_reg_form_required = False  # if reg_form is required on regconfpricing
            if form_regconf.is_valid():
                (use_custom_reg_form,
                 reg_form_id,
                 bind_reg_form_to_conf_only
                 ) = form_regconf.cleaned_data['use_custom_reg'].split(',')
                if use_custom_reg_form == '1':
                    if bind_reg_form_to_conf_only == '1':
                        conf_reg_form_required = True
                    else:
                        pricing_reg_form_required = True
                    regconfpricing_params.update({'reg_form_required': pricing_reg_form_required})

            form_regconfpricing = RegConfPricingSet(
                request.POST,
                queryset=RegConfPricing.objects.none(),
                prefix='regconfpricing',
                **regconfpricing_params
            )

            # label the form sets
            form_speaker.label = _("Speaker(s)")
            form_regconfpricing.label = _("Pricing(s)")

            forms = [
                form_event,
                form_place,
                form_speaker,
                form_organizer,
                form_sponsor,
                form_regconf,
                form_attendees,
                form_regconfpricing
            ]

            if all([form.is_valid() for form in forms]):

                # pks have to exist; before making relationships
                place = form_place.save()
                regconf = form_regconf.save()
                speakers = form_speaker.save()
                organizer = form_organizer.save()
                sponsor = form_sponsor.save()
                regconf_pricing = form_regconfpricing.save()

                event = form_event.save(commit=False)
                event.display_event_registrants = form_attendees.cleaned_data['display_event_registrants']
                event.display_registrants_to = form_attendees.cleaned_data['display_registrants_to']

                # update all permissions and save the model
                event = update_perms_and_save(request, form_event, event)
                groups = form_event.cleaned_data['groups']
                event.groups.set(groups)
                event.set_primary_group()
                if is_template:
                    event.status_detail = 'template'
                event.save(log=False)

                assign_files_perms(place)
                assign_files_perms(organizer)
                assign_files_perms(sponsor)

                # handle image
                f = form_event.cleaned_data['photo_upload']
                if f:
                    image = EventPhoto()
                    image.object_id = event.id
                    image.content_type = ContentType.objects.get_for_model(event.__class__)
                    image.creator = request.user
                    image.creator_username = request.user.username
                    image.owner = request.user
                    image.owner_username = request.user.username
                    filename = "{}-{}".format(event.id, f.name)
                    f.file.seek(0)
                    image.file.save(filename, f)
                    event.image = image

                # make dict (i.e. speaker_bind); bind speaker with speaker image
                pattern = re.compile(r'speaker-\d+-name')
                speaker_keys = list(set(re.findall(pattern, ' '.join(request.POST))))
                speaker_bind = {}
                for speaker_key in speaker_keys:  # loop through speaker form items
                    speaker_name = request.POST.get(speaker_key)
                    if speaker_name:  # if speaker name found in request
                        speaker_file = request.FILES.get(speaker_key.replace('name','file'))
                        if speaker_file:  # if speaker file found in request
                            # e.g. speaker_bind['eloy zuniga'] = <file>
                            speaker_bind[speaker_name] = speaker_file

                for speaker in speakers:
                    speaker.event.set([event])
                    speaker.save()
                    assign_files_perms(speaker)

                    # match speaker w/ speaker image
                    binary_files = []
                    if speaker.name in speaker_bind:
                        binary_files = [speaker_bind[speaker.name]]
                    files = File.objects.save_files_for_instance(request, speaker, files=binary_files)

                    for f in files:
                        f.allow_anonymous_view = event.allow_anonymous_view
                        f.allow_user_view = event.allow_user_view
                        f.allow_member_view = event.allow_member_view
                        f.save()

                if not conf_reg_form_required and regconf.reg_form:
                    regconf.reg_form = None
                    regconf.save()

                for regconf_price in regconf_pricing:
                    regconf_price.reg_conf = regconf

                    if not pricing_reg_form_required:
                        regconf_price.reg_form = None

                    regconf_price.save()

                organizer.event.set([event])
                organizer.save() # save again

                sponsor.event.set([event])
                sponsor.save()

                # update event
                event.place = place
                event.registration_configuration = regconf
                event.save(log=False)

                if form_event.cleaned_data['is_recurring_event']:
                    init_date = event.start_dt
                    init_end = event.end_dt
                    event_length = init_end - init_date
                    freq = int(form_event.cleaned_data['frequency'])
                    r_type = int(form_event.cleaned_data['repeat_type'])
                    end_recurring = form_event.cleaned_data['end_recurring']
                    if settings.USE_TZ:
                        end_recurring = datetime.combine(end_recurring, datetime.max.time(), tzinfo=event.timezone)
                    else:
                        end_recurring = datetime.combine(end_recurring, datetime.max.time())
                    recur_every = form_event.cleaned_data['recurs_on']
                    recur_event = RecurringEvent(repeat_type=r_type,
                                                 frequency=freq,
                                                 starts_on=init_date,
                                                 ends_on=end_recurring)
                    recur_event.save()
                    event.is_recurring_event = True
                    event.recurring_event = recur_event
                    event.save()

                    event_list = get_recurrence_dates(r_type, init_date, end_recurring, freq, recur_every)[:20]
                    for counter in range(1, len(event_list)):
                        new_event = copy_event(event, request.user, reuse_rel=True)
                        new_event.start_dt = event_list[counter]
                        new_event.end_dt = event_list[counter] + event_length
                        new_event.is_recurring_event = True
                        new_event.recurring_event = recur_event
                        new_event.allow_anonymous_view = event.allow_anonymous_view
                        new_event.save()

                        reg_conf = new_event.registration_configuration
                        # Do not copy custom reg form on registration configuration
                        reg_conf.use_custom_reg_form = False
                        reg_conf.reg_form = None
                        reg_conf.bind_reg_form_to_conf_only = False
                        reg_conf.save()
                        for pricing in reg_conf.regconfpricing_set.all():
                            start_dt_diff = pricing.start_dt - event.start_dt
                            end_dt_diff = pricing.end_dt - event.end_dt
                            # Do not copy custom reg form on pricings
                            pricing.reg_form = None
                            # Adjust pricing dates
                            pricing.start_dt = new_event.start_dt + start_dt_diff
                            pricing.end_dt = new_event.end_dt + end_dt_diff
                            pricing.save()
                    msg_string = 'Successfully added the recurring event %s' % str(event)
                    messages.add_message(request, messages.SUCCESS, _(msg_string))
                    redirect_url = reverse('event.recurring', args=[event.pk])
                else:
                    msg_string = 'Successfully added %s' % str(event)
                    messages.add_message(request, messages.SUCCESS, _(msg_string))
                    redirect_url = reverse('event', args=[event.pk])

                # notification to administrator(s) and module recipient(s)
                recipients = get_notice_recipients('site', 'global', 'allnoticerecipients')
                if recipients and notification:
                    notification.send_emails(recipients, 'event_added', {
                        'event':event,
                        'user':request.user,
                        'registrants_paid':event.registrants(with_balance=False),
                        'registrants_pending':event.registrants(with_balance=True),
                        'SITE_GLOBAL_SITEDISPLAYNAME': get_setting('site', 'global', 'sitedisplayname'),
                        'SITE_GLOBAL_SITEURL': get_setting('site', 'global', 'siteurl'),
                    })
                checklist_update('add-event')
                return HttpResponseRedirect(redirect_url)

        else:  # if not post request
            event_init = {}

            # default to 30 days from now
            mydate = timezone.now()+timedelta(days=30)
            offset = timedelta(hours=2)

            if parent_event_id:
                event_init['parent'] = parent_event_id
                event_init['event_relationship'] = 'child'

            if all((year, month, day)):
                date_str = '-'.join([year,month,day])
                time_str = '10:00 AM'
                dt_str = "{} {}".format(date_str, time_str)
                dt_fmt = '%Y-%m-%d %H:%M %p'

                start_dt = datetime.strptime(dt_str, dt_fmt)
                end_dt = datetime.strptime(dt_str, dt_fmt) + offset

                event_init['start_dt'] = start_dt
                event_init['end_dt'] = end_dt
            else:
                start_dt = mydate
                end_dt = start_dt + offset

                event_init['start_dt'] = start_dt
                event_init['end_dt'] = end_dt

            reg_init = {
                'start_dt':start_dt,
                'end_dt':end_dt,
            }

            # single forms
            form_event = form_class(user=request.user, initial=event_init, parent_event_id=parent_event_id, is_template=is_template)
            form_place = PlaceForm(prefix='place')
            form_organizer = OrganizerForm(prefix='organizer')
            form_regconf = Reg8nEditForm(initial=reg_init, prefix='regconf',
                                         reg_form_queryset=reg_form_queryset,)
            form_attendees = DisplayAttendeesForm()

            # form sets
            form_speaker = SpeakerFormSet(
                queryset=Speaker.objects.none(),
                prefix='speaker',
                auto_id='speaker_formset'
            )

            form_regconfpricing = RegConfPricingSet(
                queryset=RegConfPricing.objects.none(),
                prefix='regconfpricing',
                auto_id='regconfpricing_formset',
                **regconfpricing_params
            )

            # label the form sets
            form_speaker.label = _("Speaker(s)")
            form_regconfpricing.label = _("Pricing(s)")

        # response
        return render_to_resp(request=request, template_name=template_name,
            context={
            'is_template': is_template,
            'use_zoom_integration': get_setting("module", "events", "enable_zoom"),
            'multi_event_forms':[
                form_event,
                form_place,
                form_organizer,
                form_sponsor,
                form_speaker,
                form_regconf,
                form_attendees,
                form_regconfpricing
                ],
            })
    else:
        raise Http403


@is_enabled('events')
@login_required
def delete(request, id, template_name="events/delete.html"):
    event = get_object_or_404(Event.objects.get_all(), pk=id)

    is_template = event.status_detail == 'template'

    if has_perm(request.user, 'events.delete_event'):
        if request.method == "POST":
            parent_event = event.parent
            eventlog = EventLog.objects.log(instance=event)
            if eventlog:
                eventlog_url = reverse('event_log', args=[eventlog.pk])
            else:
                eventlog_url = ''
            # send email to admins
            recipients = get_notice_recipients('site', 'global', 'allnoticerecipients')
            if recipients and notification:
                notification.send_emails(recipients, 'event_deleted', {
                    'event': event,
                    'request': request,
                    'user': request.user,
                    'registrants_paid': event.registrants(with_balance=False),
                    'registrants_pending': event.registrants(with_balance=True),
                    'eventlog_url': eventlog_url,
                    'SITE_GLOBAL_SITEDISPLAYNAME': get_setting('site', 'global', 'sitedisplayname'),
                    'SITE_GLOBAL_SITEURL': get_setting('site', 'global', 'siteurl'),
                })

            if event.image:
                event.image.delete()

            event.delete(log=False)
            msg_string = 'Successfully deleted %s' % str(event)
            messages.add_message(request, messages.SUCCESS, _(msg_string))

            if is_template:
                return HttpResponseRedirect(reverse('event.templates_list'))

            if parent_event:
                return HttpResponseRedirect(reverse('event', args=[parent_event.id]))

            return HttpResponseRedirect(reverse('event.search'))

        return render_to_resp(request=request, template_name=template_name,
            context={'event': event})
    else:
        raise Http403


@is_enabled('events')
@login_required
def delete_recurring(request, id, template_name="events/delete_recurring.html"):
    event = get_object_or_404(Event, pk=id)

    if not has_perm(request.user,'events.delete_event'):
        raise Http403

    if not event.is_recurring_event:
        raise Http404

    event_list = event.recurring_event.event_set.all()
    if request.method == "POST":
        recurring_manager = event.recurring_event
        for event in event_list:
            eventlog = EventLog.objects.log(instance=event)
            # send email to admins
            recipients = get_notice_recipients('site', 'global', 'allnoticerecipients')
            if recipients and notification:
                notification.send_emails(recipients,'event_deleted', {
                    'event':event,
                    'request':request,
                    'user':request.user,
                    'registrants_paid':event.registrants(with_balance=False),
                    'registrants_pending':event.registrants(with_balance=True),
                    'eventlog_url': reverse('event_log', args=[eventlog.pk]),
                    'SITE_GLOBAL_SITEDISPLAYNAME': get_setting('site', 'global', 'sitedisplayname'),
                    'SITE_GLOBAL_SITEURL': get_setting('site', 'global', 'siteurl'),
                })
            reg_conf = event.registration_configuration
            if event.image:
                event.image.delete()
            event.delete()

            # The one-to-one relationship is on events which
            # doesn't delete the registration_configuration record.
            # The delete must occur on registration_configuration
            # for both to be deleted. An honest accident on
            # one-to-one fields.
            try:
                reg_conf.delete()
            except:
                # roll back the transaction to fix the error for postgresql
                #"current transaction is aborted, commands ignored until
                # end of transaction block"
                connection._rollback()
        recurring_manager.delete()
        msg_string = 'Successfully deleted the recurring event for "%s"' % str(event)
        messages.add_message(request, messages.SUCCESS, _(msg_string))

        return HttpResponseRedirect(reverse('event.search'))

    return render_to_resp(request=request, template_name=template_name,
            context={'event': event, 'events': event_list})


@is_enabled('events')
@login_required
def recurring_details(request, id, template_name="events/recurring_view.html"):
    event = get_object_or_404(Event, pk=id)

    if not event.is_recurring_event:
        raise Http404

    recurring_detail = event.recurring_event
    event_list = recurring_detail.event_set.order_by('start_dt')

    return render_to_resp(request=request, template_name=template_name,
            context={'event':event, 'recurring_event':recurring_detail, 'events':event_list})


@is_enabled('events')
def register_pre(request, event_id, template_name="events/reg8n/register_pre2.html"):
    event = get_object_or_404(Event, pk=event_id)

    reg_conf=event.registration_configuration
    #anony_reg8n = get_setting('module', 'events', 'anonymousregistration')

    # check spots available
    limit = event.get_limit()
    spots_taken, spots_available = event.get_spots_status()

    if limit > 0 and spots_available == 0:
        if not request.user.profile.is_superuser:
            # is no more spots available, redirect to event view.
            return multi_register_redirect(request, event, _('Registration is full.'))
    event.limit, event.spots_taken, event.spots_available = limit, spots_taken, spots_available

    pricings = reg_conf.get_available_pricings(request.user,
                                               is_strict=False,
                                               spots_available=spots_available
                                               )

    individual_pricings = pricings.filter(quantity=1).order_by('position', '-price')
    table_pricings = pricings.filter(quantity__gt=1).order_by('position', '-price')

    if not (individual_pricings or table_pricings):
        raise Http404

    return render_to_resp(request=request, template_name=template_name, context={
        'event':event,
        'individual_pricings': individual_pricings,
        'table_pricings': table_pricings,
        'quantity_options': list(range(31))
    })


def multi_register_redirect(request, event, msg):
    messages.add_message(request, messages.INFO, msg)
    return HttpResponseRedirect(reverse('event', args=(event.pk,),))


@is_enabled('events')
@superuser_required
def member_register(request, event_id, form_class=MemberRegistrationForm,
                    template_name="events/reg8n/member-register.html"):
    """
    Admin only tool to register a user or one or more members
    """

    event = get_object_or_404(Event, pk=event_id)

    # check if event allows registration
    if not (event.registration_configuration and
            event.registration_configuration.enabled):
        msg_string = 'Registration is disabled for event %s' % str(event)
        messages.add_message(request, messages.INFO, _(msg_string))
        return HttpResponseRedirect(reverse('event', args=[event_id]))

    spots_taken, spots_available = event.get_spots_status()
    reg_conf=event.registration_configuration
    pricings = reg_conf.get_available_pricings(request.user,
                                               is_strict=False,
                                               spots_available=spots_available)
    pricings = pricings.filter(quantity=1)
    if pricings.count() == 0:
        msg_string = f'No pricing is available or registration limit has reached for event {event.title}'
        messages.add_message(request, messages.ERROR, _(msg_string))

    user_initial = None
    if 'user' in request.GET:
        try:
            user_id = int(request.GET['user'])
        except:
            user_id = None
        if user_id and User.objects.filter(id=user_id).exists():
            u = User.objects.get(id=user_id)
            user_initial = {'user': user_id,
                        'user_display': f'{u.last_name}, {u.first_name} ({u.username}) - {u.email}'}
    form = form_class(event, pricings, request.POST or None, initial=user_initial)
    for_member = 'member_ids' in form.fields

    if request.method == "POST":
        if form.is_valid():
            registration_ids = create_member_registration(request.user, event, form, for_member=for_member)
            if for_member:
                msg_string = f'Successfully registered members for event {str(event)}. '
            else:
                user_id = int(form.cleaned_data['user'])
                user = User.objects.get(id=user_id)
                msg_string = f'Successfully registered user {user} for event {str(event)}. '
            details = ', '.join([f'<a style="color: inherit;" href="{reverse("event.registration_confirmation", args=[event.pk, reg_id])}">R-{reg_id}</a>' for reg_id in registration_ids])
            msg_string += f'View details: {details}'
            msg_string += f'<br /><br />'
            msg_string += f'<a style="color: inherit;" href="{reverse("event.user_register", args=[event.pk])}">Register More Users</a>'
            messages.add_message(request, messages.SUCCESS, _(msg_string))
            # log an event
            if registration_ids:
                EventLog.objects.log(instance=event, description=f"Registration IDs: {str(registration_ids)}")
            return HttpResponseRedirect(reverse('event', args=[event_id]))


    return render_to_resp(request=request, template_name=template_name, context={
        'event':event,
        'form': form,
        'for_member': for_member
    })

@is_enabled('events')
@login_required
def purchase_assets(request, event_id, form_class=AssetsPurchaseForm,
                    template_name="events/reg8n/purchase-assets.html"):
    """
    Event assets purchase.
    """
    event = get_object_or_404(Event, pk=event_id)
    if event.parent:
        # this is a child event
        raise Http404

    reg_conf = event.registration_configuration

    # check if event allows assets purchase
    if not event.is_over:
        # event not over yet,
        if reg_conf and reg_conf.enabled:
            msg_string = _(f'Registration is still open. You can register for the event {event.title}')
        else:
            msg_string = _('Event is not over yet')
        messages.add_message(request, messages.INFO, msg_string)
        return HttpResponseRedirect(reverse('event', args=[event_id]))

    if not reg_conf.available_for_purchase:
        msg_string = _('No assets are available for purchasing for this event.')
        messages.add_message(request, messages.INFO, msg_string)
        return HttpResponseRedirect(reverse('event', args=[event_id]))

    pricings = reg_conf.get_assets_purchase_available_pricings(request.user)
    pricings = pricings.filter(quantity=1)
    if pricings.count() == 0:
        msg_string = f'No pricing is available for event {event.title}'
        messages.add_message(request, messages.ERROR, _(msg_string))

    initial = {}
    if not request.user.is_superuser:
        initial = {'first_name':request.user.first_name,
                    'last_name':request.user.last_name,
                    'email':request.user.email,}
        if hasattr(request.user, 'profile'):
            profile = request.user.profile
            initial.update({'phone': profile.phone})
    form = form_class(event, pricings, request.POST or None,
                      request_user=request.user, initial=initial)

    if request.method == "POST":
        if form.is_valid():
            assets_purchaser = form.save(commit=False)
            # find user record
            if assets_purchaser.email.lower() == request.user.email.lower():
                assets_purchaser.user = request.user
            else:
                user = User.objects.filter(email__iexact=assets_purchaser.email).first()
                if user:
                    assets_purchaser.user = user
            assets_purchaser.event = event
            assets_purchaser.amount = assets_purchaser.pricing.price
            assets_purchaser.save()
            # create invoice
            assets_purchaser.save_invoice(request.user)

            # log an event
            EventLog.objects.log(instance=assets_purchaser)

            # redirect to online payment
            if assets_purchaser.payment_method.machine_name.lower() == 'credit-card' \
                and assets_purchaser.invoice.balance > 0:
                return HttpResponseRedirect(reverse('payment.pay_online',
                                    args=[assets_purchaser.invoice.id,
                                          assets_purchaser.invoice.guid]))
            elif assets_purchaser.invoice.balance == 0:
                assets_purchaser.status_detail = 'approved'
                assets_purchaser.save()

                assets_purchaser.email_purchased()
                assets_purchaser.email_purchased(to_admin=True)
                msg_string = _('Successfully purchased event assets. Thank you!')
                messages.add_message(request, messages.SUCCESS, _(msg_string))
                return HttpResponseRedirect(reverse('event', args=[event_id]))

            return HttpResponseRedirect(reverse('invoice.view', args=[assets_purchaser.invoice.id]))


    return render_to_resp(request=request, template_name=template_name,
           context={
            'event':event,
            'form': form,
    })


@is_enabled('events')
@superuser_required
def register_user_lookup(request):
    q = request.GET['term']

    users = User.objects.filter(
             Q(first_name__istartswith=q)
           | Q(last_name__istartswith=q)
           | Q(username__istartswith=q)
           | Q(email__istartswith=q)).order_by('last_name')[:10]

    results = []
    for u in users:
        value = f'{u.last_name}, {u.first_name} ({u.username}) - {u.email}'
        u_dict = {'id': u.id, 'label': value, 'value': value}
        results.append(u_dict)
    return JsonResponse(results, safe=False)


@is_enabled('events')
@login_required
def sessions_list(request, registrant_id, template_name="events/registrants/sessions_list.html"):
    registrant = get_object_or_404(Registrant, pk=registrant_id)
    event = registrant.registration.event

    perms = (
        has_perm(request.user, 'events.change_registrant', registrant),
        request.user == registrant.user,
    )

    if not any(perms):
        raise Http403

    if registrant.cancel_dt:
        return HttpResponseRedirect(reverse('event.registration_confirmation', args=(event.id, registrant.registration.id,)))

    reg_child_events = RegistrantChildEvent.objects.filter(registrant=registrant)
    reg_child_events = reg_child_events.order_by('child_event__start_dt')
    attend_dates = sorted(set(reg_child_events.values_list('child_event__start_dt__date', flat=True)))

    if reg_child_events.count() == 0:
        return HttpResponseRedirect(reverse('event.registration_edit', args=(registrant.registration.id,)))

    return render_to_resp(
        request=request, template_name=template_name, context={
            'event': event,
            'registrant': registrant,
            'attend_dates': attend_dates,
            'reg_child_events': reg_child_events,
            'can_edit': request.user.is_superuser or (not event.is_over and not registrant.registration_closed)
        })


@is_enabled('events')
@login_required
def sessions_edit(request, registrant_id, template_name="events/reg8n/register_child_events.html"):
    registrant = get_object_or_404(Registrant, pk=registrant_id)

    perms = (
        has_perm(request.user, 'events.change_registrant', registrant),  # has perm
        request.user == registrant.user,
    )

    if not any(perms):
        raise Http403

    event = registrant.registration.event

    if registrant.cancel_dt:
        return HttpResponseRedirect(reverse('event.registration_confirmation', args=(event.id, registrant.registration.id,)))

    redirect_url = reverse('event.sessions', args=(registrant_id,))

    if (event.is_over or registrant.registration_closed) and not request.user.is_superuser:
        # event is over, sessions shouldn't be edited
        return HttpResponseRedirect(redirect_url)

    has_error = False

    if request.POST:
        keys = [key for key in request.POST if f'{registrant.pk}-' in key]
        child_event_pks = list()
        for key in keys:
            child_event_pk = request.POST[key]
            if child_event_pk:
                child_event_pks.append(child_event_pk)
        try:
            registrant.register_child_events(child_event_pks, request.user.is_superuser)
            msg_string = 'Successfully updated sessions'
            messages.add_message(request, messages.SUCCESS, _(msg_string))
        except Exception as e:
            has_error = True
            messages.set_level(request, messages.ERROR)
            messages.add_message(request, messages.ERROR, e.args[0])

        if not has_error:
            # Drop credits if a course is removed from this registration
            RegistrantCredits.objects.filter(registrant=registrant
                                ).exclude(event_id__in=child_event_pks).delete()
            return HttpResponseRedirect(redirect_url)

    forms = []
    form = ChildEventRegistrationForm(registrant, request.user.profile.is_superuser)
    if form.fields:
        forms.append(form)

    if not forms:
        return HttpResponseRedirect(redirect_url)

    return render_to_resp(
        request=request, template_name=template_name, context={
            'forms': forms,
            'registrants': [registrant],
            'use_full_dates': request.user.is_superuser
        })


@is_enabled('events')
def register_child_events(request, registration_id, guid=None,  template_name="events/reg8n/register_child_events.html"):
    registration = get_object_or_404(Registration, pk=registration_id)

    perms = (
        has_perm(request.user, 'events.change_registration', registration),  # has perm
        request.user.is_authenticated and request.user == registration.registrant.user,  # main registrant
        guid and registration.guid == guid,  # has secret hash
    )

    if not any(perms):
        raise Http403

    # if not paid and payment is required, redirect to payment
    if registration.status() == 'payment-required' and registration.event.registration_configuration.can_pay_online:
        return HttpResponseRedirect(reverse('payment.pay_online', args=(registration.invoice.id, registration.invoice.guid)))


    args = [registration.event.id, registration.id]
    if guid:
        args.append(registration.guid)
    redirect_url = reverse('event.registration_confirmation', args=args)

    has_error = False
    is_admin = request.user.profile.is_superuser

    if request.POST:
        for registrant in registration.registrant_set.all():
            if registrant.registration_closed and not is_admin:
                continue

            keys = [key for key in request.POST if f'{registrant.pk}-' in key]
            child_event_pks = list()
            for key in keys:
                child_event_pk = request.POST[key]
                if child_event_pk:
                    child_event_pks.append(child_event_pk)
            try:
                registrant.register_child_events(child_event_pks, request.user.is_superuser)
                msg_string = 'Successfully saved sub-events'
                messages.add_message(request, messages.SUCCESS, _(msg_string))
            except Exception as e:
                has_error = True
                messages.set_level(request, messages.ERROR)
                messages.add_message(request, messages.ERROR, e.args[0])

        if not has_error:
            return HttpResponseRedirect(redirect_url)

    forms = list()
    for registrant in registration.registrant_set.all():
        if registrant.registration_closed and not is_admin:
            continue

        form = ChildEventRegistrationForm(registrant, request.user.profile.is_superuser)
        if form.fields:
            forms.append(form)

    if not len(forms):
        return HttpResponseRedirect(redirect_url)

    payment_required = registration.event.registration_configuration.payment_required and registration.not_paid
    return render_to_resp(
        request=request, template_name=template_name, context={
            'forms': forms,
            'registrants': registration.registrant_set.all(),
            'use_full_dates': request.user.is_superuser,
            'registration': registration,
            'payment_required': payment_required,
            'event': registration.event
        })

@is_enabled('events')
def register(request, event_id=0,
             individual=False,
             is_table=False,
             pricing_id=None,
             template_name="events/reg8n/register.html"):
    """
    Handles both table and non-table registrations.
    Table registration requires is_table=True and a valid pricing_id.
    """
    event = get_object_or_404(Event, pk=event_id)

    # If this is a child event, redirect to the parent event's registration
    if event.nested_events_enabled and event.parent:
        return HttpResponseRedirect(reverse('event.register', args=[event.parent.pk,]))

    if event.course:
        if hasattr(settings, 'EVENTS_CUSTOM_REG8N_URL_NAME') and settings.EVENTS_CUSTOM_REG8N_URL_NAME:
            return HttpResponseRedirect(reverse(
                settings.EVENTS_CUSTOM_REG8N_URL_NAME, args=[event.id]))

    # open,validated or strict
    anony_setting = get_setting('module', 'events', 'anonymousregistration')
    event.anony_setting = anony_setting
    is_strict = anony_setting == 'strict'
    is_double_strict = is_strict and not get_setting('module', 'events', 'canregisteragain')

    flat_registrants = []
    discount_applied = False
    discount_amount = 0

    if not pricing_id:
        pricing_id = request.GET.get('pricing_id', None)
        if pricing_id:
            try:
                pricing_id = int(pricing_id)
            except ValueError:
                pricing_id = None

    if is_strict:
        # strict requires logged in
        if not request.user.is_authenticated:
            messages.add_message(request, messages.INFO,
                                _('Please log in or sign up for a user account to register for an event.'))
            return HttpResponseRedirect('{}?next={}'.format(reverse('auth_login'),
                                                        reverse('event.register', args=[event.id])))

    # check if event allows registration
    if not (event.registration_configuration and
            event.registration_configuration.enabled):
        raise Http404

    # check spots available
    limit = event.get_limit()
    spots_taken, spots_available = event.get_spots_status()

    if limit > 0 and spots_available == 0:
        if not request.user.profile.is_superuser:
            # is no more spots available, redirect to event view.
            return multi_register_redirect(request, event, _('Registration is full.'))
    event.limit, event.spots_taken, event.spots_available = limit, spots_taken, spots_available

    reg_conf=event.registration_configuration

    if not any((individual, is_table)):
        # Check if the event has both individual and table registrations.
        # If so, redirect them to the intermediate page to choose individual
        # or table.
        pricings = reg_conf.get_available_pricings(request.user,
                                                   is_strict=is_double_strict,
                                                   spots_available=spots_available)
        if not pricings:
            raise Http404

        pricing = None
        if len(pricings) > 1:
            if pricing_id:
                pricing = get_object_or_404(RegConfPricing, pk=pricing_id)
                if pricing not in pricings:
                    raise Http403
            elif get_setting('module', 'events', 'use_pre_register'):
                return HttpResponseRedirect(reverse('event.register_pre', args=(event.pk,),))

        # Set default pricing
        # If pricing wasn't set, for members, default to a member pricing, for logged in
        # users, default to a user pricing, ...
        # This can happen if either there's only 1 price available or if no pricing id
        # was indicated, but the pre-registration page is turned off.
        if not pricing:
            if request.user.profile.is_member: # member
                [pricing] = pricings.filter(allow_member=True)[:1] or [None]
            if not pricing:
                if request.user.is_authenticated: # user
                    [pricing] = pricings.filter(allow_user=True)[:1] or [None]
            if not pricing:
                pricing = pricings[0]

        if pricing.quantity == 1:
            individual = True
            event.default_pricing = pricing
        else:
            is_table = True
            pricing_id = pricing.id

    else:
        pricings = None

    event.is_table = is_table

    event.require_guests_info = reg_conf.require_guests_info

    pricing = None
    default_pricing = None
    if is_table and pricing_id:
        pricing = get_object_or_404(RegConfPricing, pk=pricing_id, reg_conf=reg_conf)
        pricings = RegConfPricing.objects.filter(id=pricing_id)
        event.free_event = pricing.price <=0
        if pricing.allow_member and not (pricing.allow_user or pricing.allow_anonymous):
            event.has_member_price = True
        default_pricing = pricing
    else:
        # get all available pricing for the Price Options to select
        if not pricings:
            pricings = reg_conf.get_available_pricings(request.user,
                                                       is_strict=is_double_strict,
                                                       spots_available=spots_available)
        pricings = pricings.filter(quantity=1)
        pricings = pricings.filter(Q(registration_cap=0) | Q(registration_cap__gt=0, spots_taken__lt=F('registration_cap')))

        event.has_member_price = pricings.filter(allow_member=True
                                                 ).exclude(
                                        Q(allow_user=True) | Q(allow_anonymous=True)
                                                ).exists()

        pricings = pricings.order_by('position', '-price')
        # registration might be closed, redirect to detail page
        if not pricings.exists():
            return HttpResponseRedirect(reverse('event', args=(event.pk,),))

        try:
            pricing_id = int(pricing_id)
        except:
            pass

        if pricing_id:
            [event.default_pricing] = RegConfPricing.objects.filter(id=pricing_id) or [None]

        event.free_event = not bool([p for p in pricings if p.price > 0])
        pricing = None

    active_user_may_required = False
    if anony_setting == 'validated' and pricings.filter(allow_anonymous=False, allow_user=True).exists():
        active_user_may_required = True

    # check if using a custom reg form
    custom_reg_form = None
    file_fields_names = ''
    if reg_conf.use_custom_reg_form:
        if reg_conf.bind_reg_form_to_conf_only:
            custom_reg_form = reg_conf.reg_form
            # Note: upload fields won't have files picked on the confirmation page
            file_fields_names = ', '.join(custom_reg_form.fields.filter(visible=True).filter(field_type='FileField').values_list('label', flat=True))

    if custom_reg_form:
        RF = FormForCustomRegForm
    else:
        RF = RegistrantForm
    #RF = RegistrantForm

    total_regt_forms = pricing and pricing.quantity or 1
    can_delete = (not is_table)
    # start the form set factory
    RegistrantFormSet = formset_factory(
        RF,
        formset=RegistrantBaseFormSet,
        can_delete=can_delete,
        max_num=total_regt_forms,
        extra=pricing and (pricing.quantity - 1) or 0
    )

    # get available addons
    addons = get_available_addons(event, request.user)
    # start addon formset factory
    RegAddonFormSet = formset_factory(
        RegAddonForm,
        formset=RegAddonBaseFormSet,
        extra=0,
    )

    # REGISTRANT formset
    post_data = request.POST or None

    params = {'prefix': 'registrant',
              'event': event,
              'user': request.user,
              'request': request,
              'is_table': is_table, # for table reg
              'default_pricing': default_pricing
              }
    # allow superuser to use admin-only pricings
    if request.user.is_superuser:
        params.update({'validate_pricing': False})

    pricing_dates_map = dict()
    if event.requires_attendance_dates and pricings:
        for price in pricings:
            pricing_dates_map.update({price.pk: price.days_price_covers})

    #if not is_table:
    # pass the pricings to display the price options
    params.update({'pricings': pricings})

    if custom_reg_form:
        params.update({"custom_reg_form": custom_reg_form})

    addon_extra_params = {'addons':addons}

    # Setting the initial or post data
    if request.method != 'POST':
        # set the initial data if logged in
        initial = {}
        if request.user.is_authenticated:
            profile = request.user.profile
            if not event.is_registrant_user(request.user):
                initial = {'first_name': request.user.first_name,
                            'last_name': request.user.last_name,
                            'email': [request.user.email, ''],}
                if custom_reg_form:
                    initial['email'] = request.user.email
                if profile:
                    initial.update({'company_name': profile.company,
                                    'phone':profile.phone,
                                    'address': profile.address,
                                    'city': profile.city,
                                    'state': profile.state,
                                    'zip': profile.zipcode,
                                    'country': profile.country,
                                    'position_title': profile.position_title})

        params.update({"initial": [initial]})

        post_data = None
    else:
        if post_data and 'add_registrant' in request.POST:
            post_data = request.POST.copy()
            post_data['registrant-TOTAL_FORMS'] = int(post_data['registrant-TOTAL_FORMS'])+ 1

        addon_extra_params.update({'valid_addons':addons})

    # check if we have any valid discount code for the event.
    # if not, we don't have to display the discount code box.
    if reg_conf.discount_eligible:
        reg_conf.discount_eligible = Discount.has_valid_discount(model=reg_conf._meta.model_name)

    # Setting up the formset
    registrant = RegistrantFormSet(post_data or None, request.FILES or None, **params)
    #print(registrant)
    addon_formset = RegAddonFormSet(request.POST or None,
                        prefix='addon',
                        event=event,
                        extra_params=addon_extra_params)

    if (request.method == 'POST') and management_forms_tampered(formsets=[registrant, addon_formset]):
        # our forms has been tampered, maliciously likely
        return HttpResponseRedirect(reverse('event.register', args=[event.pk]))


    # REGISTRATION form
    if request.method != 'POST' or registrant.is_valid():
        c = len(registrant.forms)
    else:
        c = 1
    reg_form = RegistrationForm(
            event,
            request.POST or None,
            user=request.user,
            count=c,
        )

    # remove captcha for logged in user
    if request.user.is_authenticated:
        del reg_form.fields['captcha']
    elif request.method == 'POST' and 'addmore' in request.POST:
        # captcha not required when add another was clicked
        # fixed captcha error shows when "Submit" was clicked
        reg_form.fields['captcha'].required = False
    elif request.method == 'POST' and 'commit' in request.POST and \
        'confirmed' in request.POST: #remove the captcha for confirmation
        del reg_form.fields['captcha']

    # total registrant forms
    if post_data:
        total_regt_forms = post_data['registrant-TOTAL_FORMS']
    within_available_spots = True

    do_confirmation = False
    add_more_registrants = False
    flat_ignore_fields = ["DELETE", "override"]

    # gratuity
    gratuity_form = GratuityForm(request.POST or None, reg_conf=reg_conf)
    subtotal = 0
    total_tax = 0

    if request.method == 'POST':
        if 'commit' in request.POST:

            #if not request.user.profile.is_superuser:
            within_available_spots = event.limit==0 or event.spots_available >= int(total_regt_forms)
            if all([within_available_spots,
                    reg_form.is_valid(),
                    registrant.is_valid(),
                    addon_formset.is_valid()]):

                args = [request, event, reg_form, registrant, addon_formset,
                        pricing, pricing and pricing.price or 0]

                if ('confirmed' in request.POST or file_fields_names) and gratuity_form.is_valid():
                    # graguity
                    if 'gratuity' in gratuity_form.cleaned_data:
                        gratuity = gratuity_form.cleaned_data.get('gratuity')
                        gratuity_preferred = gratuity_form.cleaned_data.get('gratuity_preferred', None)
                        if gratuity_preferred is not None:
                            gratuity = gratuity_preferred
                        gratuity = Decimal(gratuity) / 100
                    else:
                        gratuity = Decimal(0)

                    kwargs = {'admin_notes': '',
                              'custom_reg_form': custom_reg_form,
                              'gratuity': gratuity}

                    # add registration
                    reg8n, reg8n_created = add_registration(*args, **kwargs)

                    if reg8n_created:
                        registrants = reg8n.registrant_set.all().order_by('id')
                        for registrant in registrants:
                            #registrant.assign_mapped_fields()
                            if registrant.custom_reg_form_entry:
                                registrant.name = str(registrant.custom_reg_form_entry)

                            else:
                                registrant.name = ' '.join([registrant.first_name, registrant.last_name])

                        # log an event
                        EventLog.objects.log(instance=event)

                        redirect = handle_registration_payment(reg8n)
                        if redirect:
                            # redirect to online payment
                            return HttpResponseRedirect(redirect)

                        if event.nested_events_enabled and event.has_child_events:
                            if request.user.is_authenticated:
                                args=(reg8n.pk,)
                            else:
                                args=(reg8n.pk, reg8n.guid)
                            # redirect to child events registration
                            return HttpResponseRedirect(reverse('event.register_child_events', args=args))

                    else:
                        msg_string = f'You were already registered on {date_format(reg8n.create_dt)}'
                        messages.add_message(request, messages.INFO, _(msg_string))

                    return HttpResponseRedirect(reverse(
                                                    'event.registration_confirmation',
                                                    args=(event_id, reg8n.id, reg8n.guid)

                                                    ))
                else:
                    do_confirmation = True
                    # If an error happens while getting pricing, display to user
                    amount_list, discount_amount, discount_list, tax_list = get_registrants_prices(*args)

                    discount_applied = (discount_amount > 0)

                    for i, form in enumerate(registrant.forms):
                        if not is_table:
                            form.discount = discount_list[i]
                            form.final_price = amount_list[i]
                            subtotal += form.final_price

                        flat_registrants.append(form)
                        if not is_table:
                            total_tax += tax_list[i]
                    if is_table:
                        total_tax += tax_list[0]

        elif 'addmore' in request.POST:
            add_more_registrants = True

    # if not free event, store price in the list for each registrant
    price_list = []
    count = 0
    total_price = Decimal('0')
    event_price = pricing and pricing.price or 0
    individual_price = event_price

    if is_table:
#        individual_price_first, individual_price = split_table_price(
#                                                event_price, pricing.quantity)
        individual_price_first, individual_price = event_price, Decimal('0')

    # total price calculation when invalid
    for i, form in enumerate(registrant.forms):
        deleted = False
        if form.data.get('registrant-%d-DELETE' % count, False):
            deleted = True

        if is_table and i == 0:
            if i == 0:
                price_list.append({'price': individual_price_first , 'deleted':deleted})
                total_price += individual_price_first
        else:
            price_list.append({'price': individual_price , 'deleted':deleted})
            if not deleted:
                total_price += individual_price
        count += 1

    if request.method == 'POST' and addon_formset.is_valid():
        addons_price = addon_formset.get_total_price()
        total_price += addons_price

    if is_table:
        subtotal = total_price
        if discount_applied:
            subtotal -= discount_amount

    # check if we have any error on registrant formset
    has_registrant_form_errors = False
    for form in registrant.forms:
        for field in form:
            if field.errors:
                has_registrant_form_errors = True
                break
        if has_registrant_form_errors:
            break

    event_days = event.full_event_days if request.user.profile.is_superuser else event.days
    return render_to_resp(request=request, template_name=template_name, context={
        'event':event,
        'reg_conf': reg_conf,
        'event_price': event_price,
        'pricing_dates_map': json.dumps(pricing_dates_map),
        'event_days_count': len(event_days) + 1 if event_days else 0,
        'free_event': event.free_event,
        'price_list':price_list,
        'total_price':total_price,
        'pricing': pricing,
        'reg_form':reg_form,
        'custom_reg_form': custom_reg_form,
        'file_fields_names': file_fields_names,
        'registrant': registrant,
        'addons':addons,
        'addon_formset': addon_formset,
        'total_regt_forms': total_regt_forms,
        'has_registrant_form_errors': has_registrant_form_errors,
        'within_available_spots': within_available_spots,
        'flat_registrants': flat_registrants,
        'discount_applied': discount_applied,
        'do_confirmation': do_confirmation,
        'gratuity_form': gratuity_form,
        'subtotal': subtotal,
        'total_tax': round(total_tax, 2),
        'grand_total': subtotal + total_tax,
        'add_more_registrants' : add_more_registrants,
        'flat_ignore_fields' : flat_ignore_fields,
        'currency_symbol' : get_setting("site", "global", "currencysymbol") or '$',
        'active_user_may_required': active_user_may_required
    })


@is_enabled('events')
@csrf_exempt
def check_free_pass_eligibility(request, form_class=FreePassCheckForm):
    """
    Check if there is any free pass available for the corp. individual
    with the email or member_number provided.
    """
    form = form_class(request.POST or None)
    ret_dict = {'is_corp_member': False}

    if form.is_valid():
        from tendenci.apps.corporate_memberships.utils import get_user_corp_membership

        member_number = form.cleaned_data['member_number'].strip()
        email = form.cleaned_data['email'].strip()
        corp_membership = get_user_corp_membership(
                                member_number=member_number,
                                email=email)

        if corp_membership:
            ret_dict['is_corp_member'] = True
            ret_dict['pass_total'] = corp_membership.free_pass_total
            ret_dict['pass_used'] = corp_membership.free_pass_used
            ret_dict['pass_avail'] = corp_membership.free_pass_avail
            ret_dict['corp_name'] = corp_membership.corp_profile.name
            ret_dict['corp_id'] = corp_membership.id

    return HttpResponse(json.dumps(ret_dict))


# NOT used, remove later
@is_enabled('events')
def multi_register(request, event_id=0, template_name="events/reg8n/multi_register.html"):
    """
    This view has 2 POST states. Instead of a GET and a POST.
    Attempting to access this view via GET will redirect to the event
    page. The 2 POST states both require 'pricing' in request.POST.
    The first POST state comes from the event page where the price
    selections take place.
    It is identified by the presence of 'from_price_form' in request.POST.
    The second POST state comes from the page rendered by this form.
    It is identified by the presense of 'submit' in request.POST and
    absence of 'from_price_form'.
    """
    event = get_object_or_404(Event, pk=event_id)

    # check if event allows registration
    if not (event.registration_configuration and
            event.registration_configuration.enabled):
        raise Http404

    # set up pricing
    try:
        pricing, pricing_pk, amount = clean_price(request.POST['price'], request.user)
    except:
        return multi_register_redirect(request, event, _('Please choose a price.'))

    # set the event price that will be used throughout the view
    event_price = amount

    # get all pricing
    pricings = RegConfPricing.objects.filter(
        reg_conf=event.registration_configuration,
        status=True,
    )

    # check is this person is qualified to see this pricing and event_price
    qualified_pricing = get_pricing(request.user, event, pricing=pricings)
    qualifies = False
    # custom registration form
    # use the custom registration form if pricing is associated with a custom reg form

    reg_conf=event.registration_configuration

    for q_price in qualified_pricing:
        if pricing.pk == q_price['price'].pk:
            qualifies = True

    if not qualifies:
        return multi_register_redirect(request, event, _('Please choose a price.'))

    # check if use a custom reg form
    custom_reg_form = None
    if reg_conf.use_custom_reg_form:
        if reg_conf.bind_reg_form_to_conf_only:
            custom_reg_form = reg_conf.reg_form
        else:
            custom_reg_form = pricing.reg_form

    # check if this post came from the pricing form
    # and modify the request method
    # we want it to fake a get here so that
    # the client can't actually see the pricing
    # var
    if 'from_price_form' in request.POST:
        request.method = 'GET'
        request.POST = QueryDict({})

    # check if it is still open based on dates
    reg_started = registration_has_started(event, pricing=pricings)
    if not reg_started:
        return multi_register_redirect(request, event, _('Registration has been closed.'))

    # update the spots left
    limit = event.get_limit()
    spots_taken = 0
    if limit > 0:
        spots_taken = get_event_spots_taken(event)
        if spots_taken > limit:
            return multi_register_redirect(request, event, _('Registration is full.'))

    if custom_reg_form:
        RF = FormForCustomRegForm
    else:
        RF = RegistrantForm
    #RF = RegistrantForm

    # start the form set factory
    RegistrantFormSet = formset_factory(
        RF,
        formset=RegistrantBaseFormSet,
        can_delete=True,
        max_num=pricing.quantity,
        extra=(pricing.quantity - 1)
    )

    # get available addons
    addons = get_available_addons(event, request.user)

    # start addon formset factory
    RegAddonFormSet = formset_factory(
        RegAddonForm,
        formset=RegAddonBaseFormSet,
        extra=0,
    )

    # update the amount of forms based on quantity
    total_regt_forms = pricing.quantity

    # REGISTRANT formset
    post_data = request.POST or None

    if request.method != 'POST':
        # set the initial data if logged in
        initial = {}
        if request.user.is_authenticated:
            try:
                profile = request.user.profile
            except:
                profile = None
            initial = {'first_name':request.user.first_name,
                        'last_name':request.user.last_name,
                        'email':request.user.email,}
            if profile:
                initial.update({'company_name': profile.company,
                                'phone':profile.phone,})

        params = {'prefix': 'registrant',
                  'initial': [initial],
                  'event': event}
        if custom_reg_form:
            params.update({"custom_reg_form": custom_reg_form})

        registrant = RegistrantFormSet(**params)

        addon_formset = RegAddonFormSet(
                            prefix='addon',
                            event=event,
                            extra_params={
                                'addons':addons,
                            })

    else:
        if post_data and 'add_registrant' in request.POST:
            post_data = request.POST.copy()
            post_data['registrant-TOTAL_FORMS'] = int(post_data['registrant-TOTAL_FORMS'])+ 1

        params = {'prefix': 'registrant',
                  'event': event}
        if custom_reg_form:
            params.update({"custom_reg_form": custom_reg_form})
        registrant = RegistrantFormSet(post_data, **params)
        addon_formset = RegAddonFormSet(request.POST,
                            prefix='addon',
                            event=event,
                            extra_params={
                                'addons':addons,
                                'valid_addons':addons,
                            })

    # REGISTRATION form
    if request.method == 'POST' and 'submit' in request.POST:
        reg_form = RegistrationForm(
            event,
            pricing,
            event_price,
            request.POST,
            user=request.user,
            count=len(registrant.forms),
        )
    else:
        reg_form = RegistrationForm(
            event,
            pricing,
            event_price,
            user=request.user
        )
    if request.user.is_authenticated:
        del reg_form.fields['captcha']

    # total registrant forms
    if post_data:
        total_regt_forms = post_data['registrant-TOTAL_FORMS']

    if request.method == 'POST':
        if 'submit' in request.POST:
            if False not in (reg_form.is_valid(), registrant.is_valid(), addon_formset.is_valid()):

                # override event_price to price specified by admin
                admin_notes = ''
                if request.user.profile.is_superuser and event_price > 0:
                    if event_price != reg_form.cleaned_data['amount_for_admin']:
                        admin_notes = _("Price has been overriden for this registration. ")
                    event_price = reg_form.cleaned_data['amount_for_admin']

                reg8n, reg8n_created = add_registration(
                    request,
                    event,
                    reg_form,
                    registrant,
                    addon_formset,
                    pricing,
                    event_price,
                    admin_notes=admin_notes,
                    custom_reg_form=custom_reg_form,
                )

                site_label = get_setting('site', 'global', 'sitedisplayname')
                site_url = get_setting('site', 'global', 'siteurl')
                self_reg8n = get_setting('module', 'users', 'selfregistration')

                is_credit_card_payment = reg8n.payment_method and \
                (reg8n.payment_method.machine_name).lower() == 'credit-card' \
                and event_price > 0

                if reg8n_created:
                    registrants = reg8n.registrant_set.all().order_by('id')
                    for registrant in registrants:
                        #registrant.assign_mapped_fields()
                        if registrant.custom_reg_form_entry:
                            registrant.name = str(registrant.custom_reg_form_entry)
                        else:
                            registrant.name = ' '.join([registrant.first_name, registrant.last_name])

                    if is_credit_card_payment:
                        # online payment
                        # get invoice; redirect to online pay
                        # email the admins as well
                        email_admins(event, event_price, self_reg8n, reg8n, registrants)

                        return HttpResponseRedirect(reverse(
                            'payment.pay_online',
                            args=[reg8n.invoice.id, reg8n.invoice.guid]
                        ))
                    else:
                        # offline payment:
                        # send email; add message; redirect to confirmation
                        primary_registrant = reg8n.registrant

                        if primary_registrant and  primary_registrant.email:
                            notification.send_emails(
                                [primary_registrant.email],
                                'event_registration_confirmation',
                                {
                                    'SITE_GLOBAL_SITEDISPLAYNAME': site_label,
                                    'SITE_GLOBAL_SITEURL': site_url,
                                    'self_reg8n': self_reg8n,
                                    'reg8n': reg8n,
                                    'registrants': registrants,
                                    'event': event,
                                    'price': event_price,
                                    'is_paid': reg8n.invoice.balance == 0
                                 },
                                True, # save notice in db
                            )
                            #email the admins as well
                            email_admins(event, event_price, self_reg8n, reg8n, registrants)

                    EventLog.objects.log(instance=event)

                else:
                    msg_string = 'You were already registered on {date_format(reg8n.create_dt)}'
                    messages.add_message(request, messages.INFO, _(msg_string))

                return HttpResponseRedirect(reverse(
                                                'event.registration_confirmation',
                                                args=(event_id, reg8n.registrant.hash)
                                                ))

    # if not free event, store price in the list for each registrant
    price_list = []
    count = 0
    total_price = Decimal(str(0.00))
    free_event = event_price <= 0

    # total price calculation when invalid
    for form in registrant.forms:
        deleted = False
        if form.data.get('registrant-%d-DELETE' % count, False):
            deleted = True
        if count % pricing.quantity == 0:
            price_list.append({'price': event_price, 'deleted':deleted})
        else:
            price_list.append({'price': 0.00 , 'deleted':deleted})
        if not deleted:
            if pricing.quantity > 1:
                total_price = event_price
            else:
                total_price += event_price
        count += 1
    addons_price = addon_formset.get_total_price()
    total_price += addons_price

    # check if we have any error on registrant formset
    has_registrant_form_errors = False
    for form in registrant.forms:
        for field in form:
            if field.errors:
                has_registrant_form_errors = True
                break
        if has_registrant_form_errors:
            break
    return render_to_resp(request=request, template_name=template_name, context={
        'event':event,
        'event_price': event_price,
        'free_event': free_event,
        'price_list':price_list,
        'total_price':total_price,
        'price': pricing,
        'reg_form':reg_form,
        'custom_reg_form': custom_reg_form,
        'registrant': registrant,
        'addons':addons,
        'addon_formset': addon_formset,
        'total_regt_forms': total_regt_forms,
        'has_registrant_form_errors': has_registrant_form_errors,
    })


def _can_edit_attendance_dates(request, reg8n, registrant):
    return registrant.can_edit_attendance_dates or \
            (request.user.is_superuser and reg8n.event.can_edit_attendance_dates_admin)


def _validate_attendance_dates(request, reg8n, registrants, updated_attendance_dates):
    is_valid = True
    total_available_days = len(reg8n.event.full_event_days)
    for index, registrant in enumerate(registrants):
        # Don't updage attendance dates or child events if registration is closed (non admin users)
        # or if nested events is not enabled, or event has no child events
        if not _can_edit_attendance_dates(request, reg8n, registrant):
            continue

        pricing = registrant.pricing


        past_dates = len(registrant.past_attendance_dates)
        registrants_updated_dates = list()
        if len(updated_attendance_dates):
            registrants_updated_dates = updated_attendance_dates[index]

        total_attendance_dates = len(registrants_updated_dates) + past_dates
        if request.user.is_superuser:
            total_attendance_dates = len(registrants_updated_dates)

        if pricing and pricing.days_price_covers:
            if pricing.days_price_covers > total_available_days:
                pricing.days_price_covers = total_available_days
            if request.user.is_superuser:
                allowed_dates = pricing.days_price_covers
            else:
                allowed_dates = pricing.days_price_covers - past_dates

            message = ''
            if allowed_dates == 0:
                # no more dates can be selected
                message = "You have used up the attendance dates covered for this pricing. Please contact event organizer if you'd like to sign up for more sessions."
            elif total_attendance_dates > allowed_dates:
                message = f'Select up to { allowed_dates } dates for {registrant.first_name } { registrant.last_name}'
            if message:
                messages.set_level(request, messages.ERROR)
                messages.add_message(request, messages.ERROR, _(message))
                is_valid = False

    return is_valid


@is_enabled('events')
def registration_edit(request, reg8n_id=0, guid='', template_name="events/reg8n/reg8n_edit.html"):
    from tendenci.apps.trainings.models import Certification
    if request.user.is_authenticated:
        reg8n = get_object_or_404(Registration, pk=reg8n_id)
        perms = (
            has_perm(request.user, 'events.change_registration', reg8n),  # has perm
            request.user == reg8n.registrant.user,  # main registrant
        )
        if not any(perms):
            raise Http403
    elif guid:
        reg8n = get_object_or_404(Registration, pk=reg8n_id, guid=guid)
    else:
        raise Http403

    registrants = reg8n.registrant_set.filter(cancel_dt__isnull=True).order_by('id')

    custom_reg_form = None
    reg_conf = reg8n.event.registration_configuration
    if reg_conf.use_custom_reg_form:
        if reg_conf.bind_reg_form_to_conf_only:
            custom_reg_form = reg_conf.reg_form
        else:
            custom_reg_form = reg8n.reg_conf_price.reg_form

    # The form expects yyyy-mm-dd, but the dates coming back in
    # are Mmm, d, yyyy... Correct the format to prevent invalid
    # choice errors.
    post_data = None
    updated_attendance_dates = list()
    if request.POST:
        post_data = request.POST.copy()
        keys = [x for x in post_data if 'attendance_dates' in x]
        for key in keys:
            attendance_dates = post_data.getlist(key)
            formatted_attendance_dates = [dparser.parse(x).strftime("%Y-%m-%d") for x in attendance_dates]
            post_data.setlist(key, formatted_attendance_dates)
            updated_attendance_dates.append(formatted_attendance_dates)

    if custom_reg_form:
        # use formset_factory for custom registration form
        RegistrantFormSet = formset_factory(
            FormForCustomRegForm,
            formset=RegistrantBaseFormSet,
            max_num=reg8n.registrant_set.filter(registration=reg8n).count(),
            extra=0
        )

        # check and populate for any missing entry
        attendance_dates = list()
        for registrant in registrants:
            if not registrant.custom_reg_form_entry:
                registrant.populate_custom_form_entry()
            attendance_dates.append(registrant.attendance_dates)

        entry_ids = reg8n.registrant_set.filter(cancel_dt__isnull=True
                                                ).values_list('custom_reg_form_entry',
                                                              flat=True).order_by('id')

        entries = CustomRegFormEntry.objects.filter(pk__in=entry_ids)

        params = {'prefix': 'registrant',
                  'custom_reg_form': custom_reg_form,
                  'entries': entries,
                  'user': request.user,
                  'event': reg8n.event,
                  'edit_mode': True}

        if request.method != 'POST':
            # build initial
            check_cert = True if reg8n.event.course else False
            params.update({'initial': get_custom_registrants_initials(entries, check_cert=check_cert, attendance_dates=attendance_dates),})
        formset = RegistrantFormSet(post_data, request.FILES or None, **params)
    else:
        fields=('salutation', 'first_name', 'last_name', 'mail_name', 'email',
                    'position_title', 'company_name', 'phone', 'address', 'city',
                    'state', 'zip', 'country', 'meal_option', 'comments')
        fields = [field_name for field_name in fields
                     if ((get_setting('module', 'events', 'regform_%s_visible' % field_name) and field_name != 'zip')\
                        or (field_name == 'zip' and get_setting('module', 'events', 'regform_zip_code_visible')))]

        if reg8n.event.requires_attendance_dates:
            fields.append('attendance_dates')

        if reg8n.event.course:
            fields.append('certification_track')
        if request.user.is_superuser and get_setting('module', 'events', 'allowpricingupdate'):
            fields.append('pricing')

        # use modelformset_factory for regular registration form
        RegistrantFormSet = modelformset_factory(
            Registrant, extra=0,
            formfield_callback=lambda field: attendance_dates_callback(field, reg8n.event, request.user.is_superuser),
            fields=fields)

        formset = RegistrantFormSet(post_data,
                                    queryset=Registrant.objects.filter(registration=reg8n,
                                                                       cancel_dt__isnull=True).order_by('id'))

    # required fields only stay on the first form
    for i, form in enumerate(formset.forms):
        for key in form.fields:
            if i > 0:
                form.fields[key].required = False
            else:
                if key in ['phone', 'company_name']:
                    form.fields[key].required = False
        # certification_track
        if 'certification_track' in form.fields:
            form.fields['certification_track'].choices = reg8n.event.get_certification_choices()
            form.fields['certification_track'].required = False
        if 'pricing' in form.fields:
            from .forms import _get_price_labels
            form.fields['pricing'].label_from_instance = _get_price_labels
            form.fields['pricing'].queryset = form.fields['pricing'].queryset.filter(reg_conf=reg_conf)
            form.fields['pricing'].empty_label = None
            form.fields['pricing'].help_text = _('ADMIN ONLY. If you change the pricing, the associated invoice will NOT be changed. Make sure you manually adjust it.')

    if request.method == 'POST':
        redirect = True
        is_valid_attendance_dates = _validate_attendance_dates(request, reg8n, registrants, updated_attendance_dates)
        if formset.is_valid() and is_valid_attendance_dates:
            updated = False
            if custom_reg_form:
                for form in formset.forms:
                    entry = form.save(reg8n.event)
                    for reg in entry.registrants.all():
                        if reg8n.event and reg8n.event.course:
                            # certification_track
                            try:
                                certification_id = int(form.cleaned_data.get('certification_track', 0) or 0)
                            except ValueError:
                                certification_id = 0
                            if certification_id:
                                [reg.certification_track] = Certification.objects.filter(id=certification_id)[:1] or [None]
                            else:
                                reg.certification_track = None

                        reg.initialize_fields()
                updated = True
            else:
                instances = formset.save()
                if instances: updated = True


            attendance_dates_changed = False
            for index, registrant in enumerate(registrants):
                if not _can_edit_attendance_dates(request, reg8n, registrant):
                    continue

                registrants_updated_dates = list()
                if len(updated_attendance_dates):
                    registrants_updated_dates = updated_attendance_dates[index]
                original_dates = registrant.attendance_dates if request.user.is_superuser else registrant.upcoming_attendance_dates
                if registrants_updated_dates != original_dates:
                    updated_dates = list()
                    if not request.user.is_superuser:
                        updated_dates = registrant.past_attendance_dates
                    updated_dates.extend(registrants_updated_dates)
                    registrant.attendance_dates = updated_dates
                    registrant.save(update_fields=['attendance_dates'])
                    attendance_dates_changed = True

                # If using a non custom form, attendance dates were already saved
                # Compare with child events to see if attendance dates were udpated
                if not custom_reg_form and not attendance_dates_changed and not 'child_events' in request.POST:
                    has_child_events_on_other_days = registrant.child_events.exclude(
                        child_event__start_dt__date__in=registrant.attendance_dates,
                    ).exists()
                    if has_child_events_on_other_days:
                        attendance_dates_changed = True
                    else:
                        for date in registrant.upcoming_attendance_dates:
                            if not registrant.child_events.filter(child_event__start_dt__date=dparser.parse(date)).exists():
                                attendance_dates_changed = True
                            if attendance_dates_changed:
                                break

            args = [reg8n.event.id, reg8n.id]
            if guid:
                args.append(reg8n.guid)
            reg8n_conf_url = reverse('event.registration_confirmation',
                                    args=args)

            if updated:
                EventLog.objects.log(instance=reg8n)

                msg = _('Registrant(s) info updated')
            else:
                msg = _('No changes made to the registrant(s)')

            messages.add_message(request, messages.INFO, msg)

            if ('child_events' in request.POST or attendance_dates_changed) and redirect:
                if request.user.is_authenticated:
                    args=(reg8n.pk,)
                else:
                    args=(reg8n.pk, reg8n.guid)
                return HttpResponseRedirect(reverse('event.register_child_events', args=args))
            if redirect:
                return HttpResponseRedirect(reg8n_conf_url)

    total_regt_forms = Registrant.objects.filter(registration=reg8n).count()

    # check formset error
    formset_errors = False
    for form in formset.forms:
        for field in form:
            if field.errors:
                formset_errors = True
                break
        if formset_errors:
            break

    return render_to_resp(request=request, template_name=template_name,
                    context={'formset': formset,
                                              'formset_errors':formset_errors,
                                              'total_regt_forms':total_regt_forms,
                                              'reg8n': reg8n,
                                              'is_admin': request.user.is_superuser,
                                              'registrants': registrants
                                               })


@is_enabled('events')
def cancel_registration(request, event_id, registration_id, guid='', template_name="events/reg8n/cancel_registration.html"):
    event = get_object_or_404(Event, pk=event_id)
    registration = get_object_or_404(Registration, pk=registration_id, event=event)

    # perm check
    if guid:
        if registration.guid != guid:
            raise Http403
    elif request.user.is_authenticated:
        perms = (
            has_perm(request.user, 'events.change_registration', registration),  # has perm
            request.user == registration.registrant.user,  # main registrant
        )

        if not any(perms):
            raise Http403
    else:
        raise Http403

    args = [event.id, registration.id]
    if guid:
        args.append(registration.guid)
    reg8n_conf_url = reverse('event.registration_confirmation', args=args)

    if registration.canceled:
        # already canceled
        return HttpResponseRedirect(reg8n_conf_url)

    registrants = registration.registrant_set.filter(cancel_dt__isnull=True)
    cancelled_registrants = registration.registrant_set.filter(cancel_dt__isnull=False)

    if request.method == "POST":
        # If cancellation is no longer allowed, force a refresh so that
        # "cancellation not allowed message is displayed"
        if not request.user.is_superuser:
            if not event.can_cancel:
                return HttpResponseRedirect(reverse(
                    'event.cancel_registration', args=[event.pk, registration.pk]))

        # check if already canceled. if so, do nothing
        if not registration.canceled:
            registration.cancel(request)

        return HttpResponseRedirect(reg8n_conf_url)

    for regt in registrants:
        if regt.custom_reg_form_entry:
            regt.assign_mapped_fields()
            if not regt.name:
                regt.last_name = regt.name = str(regt.custom_reg_form_entry)
    for c_regt in cancelled_registrants:
        if c_regt.custom_reg_form_entry:
            c_regt.assign_mapped_fields()
            if not c_regt.name:
                c_regt.last_name = c_regt.name = str(c_regt.custom_reg_form_entry)

    return render_to_resp(request=request, template_name=template_name,
        context={
        'event': event,
        'registration': registration,
        'registrants': registrants,
        'cancelled_registrants': cancelled_registrants,
        'guid': guid,
        })


@is_enabled('events')
def cancel_registrant(request, event_id, registrant_id, guid='', template_name="events/reg8n/cancel_registrant.html"):
    event = get_object_or_404(Event, pk=event_id)
    registrant = get_object_or_404(Registrant,
                                       registration__event=event,
                                       pk =registrant_id,)
    # check permission
    if guid:
        # check if guid is valid
        if not Registration.objects.filter(id=registrant.registration.id,
                                           guid=guid).exists():
            raise Http403
    elif request.user.is_authenticated:
        if not has_perm(request.user, 'events.change_registrant', registrant):
            if request.user != registrant.user:
                raise Http403
    else:
        raise Http403


    if registrant.cancel_dt:
        raise Http404

    if request.method == "POST":
        # If cancellation is no longer allowed, force a refresh so that
        # "cancellation not allowed message is displayed"
        if not event.can_cancel:
            return HttpResponseRedirect(reverse(
                'event.cancel_registrant', args=[event.pk, registrant.pk]))

        registrant.cancel(request)
        args = [event.id, registrant.registration.id]
        if guid:
            args.append(registrant.registration.guid)
        # back to confirm
        return HttpResponseRedirect(
            reverse('event.registration_confirmation', args=args))


    if registrant.custom_reg_form_entry:
        registrant.assign_mapped_fields()
        if not registrant.name:
            registrant.last_name = registrant.name = str(registrant.custom_reg_form_entry)

    return render_to_resp(request=request, template_name=template_name,
        context={
        'event': event,
        'registrant':registrant,
        'guid': guid,
        })


@is_enabled('events')
def month_view(request, year=None, month=None, type=None, template_name='events/month-view.html'):

    if type:  # redirect to /events/month/ if type does not exist
        if not Type.objects.filter(slug=type).exists():
            # use HttpCustomResponseRedirect to check if event
            # exists in redirects module
            return HttpCustomResponseRedirect(reverse('event.month'))

    form = EventMonthForm(request.POST or None, user=request.user)
    if request.method == 'POST' and form.is_valid():
        search_text = form.cleaned_data['search_text']
        group = form.cleaned_data['group']
        try:
            events_in = dparser.parse(form.cleaned_data['events_in'])
        except:
            events_in = ''
        event_type = form.cleaned_data['event_type']
        # If no other criteria specified, show for the next event for that group
        if group and not any([search_text, events_in, event_type]):
            [next_event] = Event.objects.filter(groups__in=[group],
                                    start_dt__gte=timezone.now()
                                    ).order_by('start_dt')[:1] or [None]
            if not next_event:
                [next_event] = Event.objects.filter(groups__in=[group],
                                    start_dt__lt=timezone.now()
                                    ).order_by('-start_dt')[:1] or [None]
            if next_event:
                month = next_event.start_dt.month
                year = next_event.start_dt.year
    else:
        group = 0
        search_text = ''
        events_in = ''
        event_type = ''

    if event_type:
        type = event_type

    # default/convert month and year
    if month and year:
        month, year = int(month), int(year)
    else:
        if events_in:
            month, year = events_in.month, events_in.year
        else:
            month, year = date.today().month, date.today().year

    if year <= 1900 or year >= 9999:
        raise Http404

    if month < 1 or month > 12:
        raise Http404

    calendar.setfirstweekday(calendar.SUNDAY)
    Calendar = calendar.Calendar

    next_month, next_year = get_next_month(month, year)
    prev_month, prev_year = get_prev_month(month, year)

    if type and "latest" in request.GET:
        current_type = Type.objects.filter(slug=type)
        current_date = datetime(month=month, day=1, year=year)
        next_date = datetime(month=next_month, day=1, year=next_year)
        if not Event.objects.filter(start_dt__gte=current_date, start_dt__lte=next_date, type=current_type[0]).exists():
            latest_event = Event.objects.filter(start_dt__gte=current_date, type=current_type[0]).order_by('start_dt').first()
            if latest_event is None:
                msg_string = 'No more %s Events were found.' % (str(current_type[0]))
                messages.add_message(request, messages.INFO, _(msg_string))
            else:
                latest_month = latest_event.start_dt.month
                latest_year = latest_event.start_dt.year
                current_date = current_date.strftime('%b %Y')
                latest_date = latest_event.start_dt.strftime('%b %Y')
                msg_string = 'No {} Events were found for {}. The next {} event is on {}, shown below.'.format(str(current_type[0]), current_date, str(current_type[0]), latest_date)
                messages.add_message(request, messages.INFO, _(msg_string))
                return HttpResponseRedirect(reverse('event.month', args=[latest_year, latest_month, current_type[0].slug]))

    # remove any params that aren't set (e.g. type)
    next_month_params = [i for i in (next_year, next_month, type) if i]
    prev_month_params = [i for i in (prev_year, prev_month, type) if i]

    next_month_url = reverse('event.month', args=next_month_params)
    prev_month_url = reverse('event.month', args=prev_month_params)

    month_names = calendar.month_name[month-1:month+2]
    weekdays = calendar.weekheader(10).split()
    cal = Calendar(calendar.SUNDAY).monthdatescalendar(year, month)

    # Check for empty pages for far-reaching years
    if abs(year - date.today().year) > 6:
        filters = get_query_filters(request.user, 'events.view_event')
        is_events = Event.objects.filter(filters).filter(
            (Q(start_dt__gte=cal[0][0]) & Q(start_dt__lte=cal[-1:][0][6])) | (Q(end_dt__gte=cal[0][0]) & Q(end_dt__lte=cal[-1:][0][6])) | (Q(end_dt__gte=cal[-1:][0][6]) & Q(start_dt__lte=cal[0][0]))).distinct()
        if not is_events:
            # Try to redirect old dates to the earliest event
            if year < date.today().year:
                latest_event = Event.objects.filter(start_dt__gte=datetime(month=month, day=1, year=year)).order_by('start_dt').first()
                if latest_event is not None:
                    latest_month = latest_event.start_dt.month
                    latest_year = latest_event.start_dt.year
                    current_date = datetime(month=month, day=1, year=year).strftime('%b %Y')
                    latest_date = latest_event.start_dt.strftime('%b %Y')
                    msg_string = 'No Events were found for {}. The next event is on {}, shown below.'.format(current_date, latest_date)
                    messages.add_message(request, messages.INFO, _(msg_string))
                    return HttpResponseRedirect(reverse('event.month', args=[latest_year, latest_month]))
            # Try to redirect far future dates to the latest event
            else:
                latest_event = Event.objects.filter(end_dt__lte=datetime(month=next_month, day=1, year=next_year)).order_by('-end_dt').first()
                if latest_event is not None:
                    latest_month = latest_event.end_dt.month
                    latest_year = latest_event.end_dt.year
                    current_date = datetime(month=month, day=1, year=year).strftime('%b %Y')
                    latest_date = latest_event.end_dt.strftime('%b %Y')
                    msg_string = 'No Events were found for {}. The next event is on {}, shown below.'.format(current_date, latest_date)
                    messages.add_message(request, messages.INFO, _(msg_string))
                    return HttpResponseRedirect(reverse('event.month', args=[latest_year, latest_month]))

    types = Type.objects.all().order_by('name')

    EventLog.objects.log()

    return render_to_resp(request=request, template_name=template_name,
        context={
        'cal':cal,
        'month':month,
        'prev_month_url':prev_month_url,
        'next_month_url':next_month_url,
        'month_names':month_names,
        'year':year,
        'weekdays':weekdays,
        'today':date.today(),
        'types':types,
        'type':type,
        'group': group,
        'search_text': search_text,
        'form': form
        })


@is_enabled('events')
def week_view(request, year=None, month=None, day=None, type=None, template_name='events/week-view.html'):

    if type:  # redirect to /events/week/ if type does not exist
        if not Type.objects.filter(slug=type).exists():
            # use HttpCustomResponseRedirect to check if event
            # exists in redirects module
            return HttpCustomResponseRedirect(reverse('event.week'))

    # default/convert month and year
    if month and year and day:
        month, year, day = int(month), int(year), int(day)
    else:
        month, year, day = date.today().month, date.today().year, date.today().day

    if year <= 1900 or year >= 9999:
        raise Http404
    if month < 1 or month > 12:
        raise Http404
    if day < 1 or day > 31:
        raise Http404

    calendar.setfirstweekday(calendar.SUNDAY)
    Calendar = calendar.Calendar(calendar.SUNDAY)
    weekdays = calendar.weekheader(10).split()

    try:
        tgtdate = date(year, month, day)
    except ValueError:
        raise Http404
    week_dates = get_week_days(tgtdate, Calendar)

    next_date = week_dates[6] + timedelta(days=1)
    prev_date = week_dates[0] + timedelta(days=-1)

    if type and "latest" in request.GET:
        current_type = Type.objects.filter(slug=type)
        current_date = datetime(month=week_dates[0].month, day=week_dates[0].day, year=week_dates[0].year)
        next_date = datetime(month=next_date.month, day=next_date.day, year=next_date.year)
        if not Event.objects.filter(start_dt__gte=current_date, start_dt__lte=next_date, type=current_type[0]).exists():
            latest_event = Event.objects.filter(start_dt__gte=current_date, type=current_type[0]).order_by('start_dt').first()
            if latest_event is None:
                msg_string = 'No more %s Events were found.' % (str(current_type[0]))
                messages.add_message(request, messages.INFO, _(msg_string))
            else:
                latest_day = latest_event.start_dt.day
                latest_month = latest_event.start_dt.month
                latest_year = latest_event.start_dt.year
                current_date = date_format(current_date, "SHORT_DATE_FORMAT")
                latest_date = date_format(latest_event.start_dt, "SHORT_DATE_FORMAT")
                msg_string = u'No %s Events were found for %s. The next %s event is on %s, shown below.' % (str(current_type[0]), current_date, str(current_type[0]), latest_date)
                messages.add_message(request, messages.INFO, _(msg_string))
                return HttpResponseRedirect(reverse('event.week', args=[latest_year, latest_month, latest_day, current_type[0].slug]))

    # remove any params that aren't set (e.g. type)
    next_week_params = [i for i in (next_date.year, next_date.month, next_date.day) if i]
    prev_week_params = [i for i in (prev_date.year, prev_date.month, prev_date.day) if i]

    next_week_url = reverse('event.week', args=next_week_params)
    prev_week_url = reverse('event.week', args=prev_week_params)

    # Check for empty pages for far-reaching years
    if abs(year - date.today().year) > 6:
        filters = get_query_filters(request.user, 'events.view_event')
        is_events = Event.objects.filter(filters).filter(
            (Q(start_dt__gte=week_dates[0]) & Q(start_dt__lte=week_dates[6])) | (Q(end_dt__gte=week_dates[0]) & Q(end_dt__lte=week_dates[6]))).distinct()
        if not is_events:
            # Try to redirect old dates to the earliest event
            if year < date.today().year:
                latest_event = Event.objects.filter(start_dt__gte=tgtdate).order_by('start_dt').first()
                if latest_event is not None:
                    latest_date = latest_event.start_dt
                    msg_string = (f'No Events were found for '
                                  f'{date_format(tgtdate, "SHORT_DATE_FORMAT")}. '
                                  f'The next event is on '
                                  f'{date_format(latest_date, "SHORT_DATE_FORMAT")}, '
                                  f'shown below.')
                    messages.add_message(request, messages.INFO, _(msg_string))
                    return HttpResponseRedirect(reverse('event.week', args=[latest_date.year, latest_date.month, latest_date.day]))
            # Try to redirect far future dates to the latest event
            else:
                latest_event = Event.objects.filter(end_dt__lte=tgtdate).order_by('-end_dt').first()
                if latest_event is not None:
                    latest_date = latest_event.end_dt
                    msg_string = (f'No Events were found for '
                                  f'{date_format(tgtdate, "SHORT_DATE_FORMAT")}. '
                                  f'The next event is on '
                                  f'{date_format(latest_date, "SHORT_DATE_FORMAT")}, '
                                  f'shown below.')
                    messages.add_message(request, messages.INFO, _(msg_string))
                    return HttpResponseRedirect(reverse('event.week', args=[latest_date.year, latest_date.month, latest_date.day]))

    types = Type.objects.all().order_by('name')

    EventLog.objects.log()

    return render_to_resp(request=request, template_name=template_name,
        context={
        'week':week_dates,
        'weekdays':weekdays,
        'next_week_url':next_week_url,
        'prev_week_url':prev_week_url,
        'cur_date':tgtdate,
        'today':date.today(),
        'types':types,
        'type':type,
        })


@is_enabled('events')
def day_view(request, year=None, month=None, day=None, template_name='events/day-view.html'):
    # set min and max constraints
    MIN_YEAR = 1900
    MAX_YEAR = timezone.now().year + 2

    year = int(year)
    if year <= MIN_YEAR or year > MAX_YEAR:
        raise Http404

    query = request.GET.get('q', None)
    form = EventSimpleSearchForm(request.GET)
    if form.is_valid():
        cat = form.cleaned_data.get('search_category', None)
        query = form.cleaned_data.get('q', None)
    else:
        cat = None
        query = ''

    try:
        day_date = datetime(year=int(year), month=int(month), day=int(day))
    except ValueError:
        raise Http404
    yesterday = day_date - timedelta(days=1)
    if yesterday.year > MIN_YEAR:
        yesterday_url = reverse('event.day', args=(
                int(yesterday.year),
                int(yesterday.month),
                int(yesterday.day)
            ))
    else:
        yesterday_url = ''
    tomorrow = day_date + timedelta(days=1)
    if tomorrow.year <= MAX_YEAR:
        tomorrow_url = reverse('event.day', args=(
                int(tomorrow.year),
                int(tomorrow.month),
                int(tomorrow.day)
            ))
    else:
        tomorrow_url = ''

    # Check for empty pages for far-reaching years
    if abs(year - date.today().year) > 6:
        filters = get_query_filters(request.user, 'events.view_event')
        is_events = Event.objects.filter(filters).filter(end_dt__gte=day_date, start_dt__lte=tomorrow)
        if cat == 'priority':
            is_events = is_events.filter(**{cat : True })
        elif query and cat:
            is_events = is_events.filter(**{cat : query})
        if not is_events:
            # Try to redirect old dates to the earliest event
            if year < date.today().year:
                latest_event = Event.objects.filter(start_dt__gte=day_date).order_by('start_dt').first()
                if latest_event is not None:
                    latest_day = latest_event.start_dt.day
                    latest_month = latest_event.start_dt.month
                    latest_year = latest_event.start_dt.year
                    msg_string = (f'No Events were found for '
                                  f'{date_format(day_date, "SHORT_DATE_FORMAT")}. '
                                  f'The next event is on '
                                  f'{date_format(latest_event.start_dt, "SHORT_DATE_FORMAT")}, '
                                  f'shown below.')
                    messages.add_message(request, messages.INFO, _(msg_string))
                    return HttpResponseRedirect(reverse('event.day', args=[latest_year, latest_month, latest_day]))
            # Try to redirect far future dates to the latest event
            else:
                latest_event = Event.objects.filter(end_dt__lte=day_date).order_by('-end_dt').first()
                if latest_event is not None:
                    latest_month = latest_event.end_dt.month
                    latest_year = latest_event.end_dt.year
                    latest_day = latest_event.end_dt.day
                    msg_string = (f'No Events were found for '
                                  f'{date_format(day_date, "SHORT_DATE_FORMAT")}. '
                                  f'The next event is on '
                                  f'{date_format(latest_event.end_dt, "SHORT_DATE_FORMAT")}, '
                                  f'shown below.')
                    messages.add_message(request, messages.INFO, _(msg_string))
                    return HttpResponseRedirect(reverse('event.day', args=[latest_year, latest_month, latest_day]))

    EventLog.objects.log()

    return render_to_resp(request=request, template_name=template_name, context={
        'date': day_date,
        'now': timezone.now(),
        'type': None,
        'yesterday': yesterday,
        'tomorrow': tomorrow,
        'yesterday_url': yesterday_url,
        'tomorrow_url': tomorrow_url,
        'form': form,
    })


@is_enabled('events')
def today_redirect(request):
    today_date = request.GET.get('today_date', None)
    try:
        today_date = datetime.strptime(today_date, '%Y-%m-%d')
    except:
        today_date = timezone.now()

    day, month, year = today_date.day, today_date.month, today_date.year
    return HttpResponseRedirect(reverse('event.day', args=(int(year), int(month), int(day))))


@login_required
def types(request, template_name='events/types/index.html'):
    if not has_perm(request.user, 'events.change_type'):
        raise Http403

    TypeFormSet = modelformset_factory(Type, form=TypeForm, extra=2, can_delete=True)

    if request.method == 'POST':
        formset = TypeFormSet(request.POST)
        if formset.is_valid():
            formset.save()

            types_added = []
            types_edited = []
            types_deleted = []

            # log "added" event_types
            for event_type in formset.new_objects:
                types_added.append(event_type.name)
                EventLog.objects.log(event_type="add", instance=event_type)

            # log "changed" event_types
            for event_type, changed_data in formset.changed_objects:
                types_edited.append(event_type.name)
                EventLog.objects.log(event_type="edit", instance=event_type)

            # log "deleted" event_types
            for event_type in formset.deleted_objects:
                types_deleted.append(event_type.name)
                EventLog.objects.log(event_type="delete", instance=event_type)

            msg_string = ''
            if types_added:
                msg_string += _('Successfully added {}. ').format(','.join(types_added))
            if types_edited:
                msg_string += _('Successfully changed {}. ').format(','.join(types_edited))
            if types_deleted:
                msg_string += _('Successfully deleted {}. ').format(','.join(types_deleted))
            if msg_string:
                messages.add_message(request, messages.SUCCESS, msg_string)

    formset = TypeFormSet()

    return render_to_resp(request=request, template_name=template_name,
        context={'formset': formset})


@login_required
def reassign_type(request, type_id, form_class=ReassignTypeForm, template_name='events/types/reassign.html'):
    # this view is used at admin backend
    # superuser required
    if not request.user.is_superuser:
        raise Http403

    type = get_object_or_404(Type, pk=type_id)

    form = form_class(request.POST or None, type_id=type.id)

    if request.method == 'POST':
        if form.is_valid():
            type.event_set.update(type=form.cleaned_data['type'])
            msg_string = 'Successfully reassigned events from type "{}" to type "{}".'.format(type, form.cleaned_data['type'])
            messages.add_message(request, messages.SUCCESS, _(msg_string))
            return redirect('event.search')

    return render_to_resp(request=request, template_name=template_name,
        context={'type': type, 'form': form})


@is_enabled('events')
def global_registrant_search(request, template_name='events/registrants/global-search.html'):
    if not has_perm(request.user, 'events.view_registrant'):
        raise Http403

    form = GlobalRegistrantSearchForm(request.GET)

    if form.is_valid():
        event = form.cleaned_data.get('event')
        start_dt = form.cleaned_data.get('start_dt')
        end_dt = form.cleaned_data.get('end_dt')

        first_name = form.cleaned_data.get('first_name')
        last_name = form.cleaned_data.get('last_name')
        email = form.cleaned_data.get('email')
        user_id = form.cleaned_data.get('user_id')

    registrants = Registrant.objects.filter(registration__invoice__isnull=False).order_by("-update_dt")

    if event:
        registrants = registrants.filter(registration__event=event)
    if start_dt:
        registrants = registrants.filter(registration__event__start_dt__gte=start_dt)
    if end_dt:
        registrants = registrants.filter(registration__event__end_dt__lte=end_dt)
    try:
        registrants = registrants.filter(user=user_id)
    except ValueError:
        pass

    registrants = (registrants.filter(first_name__icontains=first_name)
                              .filter(last_name__icontains=last_name)
                              .filter(email__icontains=email))

    return render_to_resp(request=request, template_name=template_name, context={
        'registrants': registrants,
        'form': form,
        })


@is_enabled('events')
@login_required
def registrant_search(request, event_id=0, template_name='events/registrants/search.html'):
    search_criteria = None
    search_text = None
    search_method = None
    status = request.GET.get('status', None)

    event = get_object_or_404(Event, pk=event_id)

    if not (has_perm(request.user,'events.view_registrant') or has_perm(request.user,'events.change_event', event)):
        raise Http403

    form = EventRegistrantSearchForm(request.GET)
    if form.is_valid():
        search_criteria = form.cleaned_data.get('search_criteria')
        search_text = form.cleaned_data.get('search_text')
        search_method = form.cleaned_data.get('search_method')

    registrants = Registrant.objects.filter(registration__event=event).order_by("-update_dt")
    active_registrants = registrants.filter(cancel_dt=None).count()
    canceled_registrants = registrants.exclude(cancel_dt=None).count()

    if search_criteria and search_text:
        search_type = '__iexact'
        if search_method == 'starts_with':
            search_type = '__istartswith'
        elif search_method == 'contains':
            search_type = '__icontains'
        search_filter = {'{}{}'.format(search_criteria,
                                   search_type): search_text}
        registrants = registrants.filter(**search_filter)

    if status == 'active':
        registrants = registrants.filter(cancel_dt=None)
    elif status == 'canceled':
        registrants = registrants.exclude(cancel_dt=None)

    for reg in registrants:
        if hasattr(reg, 'object'): reg = reg.object
        if reg.custom_reg_form_entry:
            reg.assign_mapped_fields()
            reg.non_mapped_field_entries = reg.custom_reg_form_entry.get_non_mapped_field_entries()
            if not reg.name:
                reg.name = str(reg.custom_reg_form_entry)

    EventLog.objects.log(instance=event)

    return render_to_resp(request=request, template_name=template_name, context={
        'event':event,
        'registrants':registrants,
        'active_registrants':active_registrants,
        'canceled_registrants':canceled_registrants,
        'form':form,
        })


@is_enabled('events')
@login_required
def registrant_roster(request, event_id=0, roster_view='', template_name='events/registrants/roster.html'):
    # roster_view in ['total', 'paid', 'non-paid']
    from django.db.models import Sum
    event = get_object_or_404(Event, pk=event_id)
    has_addons = event.has_addons
    discount_available = event.registration_configuration.discount_eligible

    if not (has_perm(request.user, 'events.view_registrant') or has_perm(request.user, 'events.change_event', event)):
        raise Http403

    sort_order = request.GET.get('sort_order', 'last_name')
    sort_type = request.GET.get('sort_type', 'asc')
    checked_in_only = request.GET.get('checked_in_only', False)

    if sort_order not in ('first_name', 'last_name', 'company_name'):
        sort_order = 'last_name'
    if sort_type not in ('asc', 'desc'):
        sort_type = 'asc'
    sort_field = sort_order
    if sort_type == 'desc':
        sort_field = '-%s' % sort_field

    payment_required = event.registration_configuration.payment_required
    if payment_required:
        if get_setting('module', 'events', 'roster_paid_only'):
            # if payment is requird, they don't want to see those not paid
            roster_view = 'paid'
    if not roster_view:  # default to total page
        roster_view = 'total'

    # paid or non-paid or total
    registrations = Registration.objects.filter(event=event, canceled=False)

    if roster_view == 'paid':
        registrations = registrations.filter(Q(invoice__balance__lte=0) | Q(invoice__isnull=True))
    elif roster_view == 'non-paid':
        registrations = registrations.filter(invoice__balance__gt=0)

    # Collect the info for custom reg form fields
    # and store the values in roster_fields_dict.
    # The key of roster_fields_dict is the entry.id.
    # The map of entry.id and registrant.id is in the
    # dictionary reg_form_entries_dict.
    # This is to reduce the # of database queries.
    roster_fields_dict = {}
    # [(110, 11), (111, 10),...]
    reg_form_entries = Registrant.objects.filter(
        registration__event=event,
        cancel_dt=None).values_list('id', 'custom_reg_form_entry')

    # a dictionary of registrant.id as key and entry as value
    reg_form_entries_dict = dict(reg_form_entries)

    if reg_form_entries:
        reg_form_field_entries = CustomRegFieldEntry.objects.filter(
            entry__in=[entry[1] for entry in reg_form_entries if entry[1] is not None],
            field__display_on_roster=1
        ).exclude(field__map_to_field__in=[
            'first_name',
            'last_name',
            'email',
            'phone',
            'position_title',
            'company_name'
        ]).select_related().values_list(
            'entry__id',
            'field__label',
            'value',
            'field__field_type',
            'id'
        ).order_by('field__position')

        if reg_form_field_entries:
            for field_entry in reg_form_field_entries:
                key = str(field_entry[0])
                if key not in roster_fields_dict:
                    roster_fields_dict[key] = []
                value = field_entry[2]
                if value and field_entry[3] == 'FileField':
                    file_name = os.path.basename(value)
                    file_url = reverse('event.registrant_file', args=[field_entry[4]])
                    value = f'<a href="{file_url}" target="_blank">{file_name}</a>'

                roster_fields_dict[key].append({'label': field_entry[1], 'value': value})

    registrants = Registrant.objects.filter(
        registration__event=event, cancel_dt=None)

    if roster_view in ('paid', 'non-paid'):
        registrants = registrants.filter(registration__in=registrations)

    if checked_in_only:
        registrants = registrants.filter(checked_in=True)
        total_checked_in = registrants.count()
    else:
        # get the total checked in
        total_checked_in = registrants.filter(checked_in=True).count()

    # Pricing title - store with the registrant to improve the performance.
    pricing_titles = RegConfPricing.objects.filter(
        reg_conf=event.registration_configuration).values_list('id', 'title')
    pricing_titles_dict = dict(pricing_titles)

    # Store the price and invoice info with registrants to reduce the # of queries.
    # need 4 mappings:
    #    1) registrant_ids to pricing_ids
    #    2) registration_ids to pricings_ids
    #    3) registrant_ids to registration_ids
    #    4) registration_ids to invoices
    reg7n_pricing_reg8n = registrants.values_list('id', 'pricing__id', 'registration__id')
    reg7n_to_pricing_dict = {item[0]: item[1] for item in reg7n_pricing_reg8n}
    reg8n_to_pricing_dict = dict(registrations.values_list('id', 'reg_conf_price__id'))
    reg7n_to_reg8n_dict = {item[0]: item[2] for item in reg7n_pricing_reg8n}
    reg8n_to_invoice_objs = registrations.values_list(
        'id',
        'invoice__id',
        'invoice__total',
        'invoice__balance',
        'invoice__admin_notes',
        'invoice__tender_date')

    reg8n_to_invoice_dict = {}
    invoice_fields = ('id', 'total', 'balance', 'admin_notes', 'tender_date')
    for item in reg8n_to_invoice_objs:
        if item[1] is None:
            reg8n_to_invoice_dict[item[0]] = dict(zip(invoice_fields, (0, 0, 0, '', '')))
        else:
            reg8n_to_invoice_dict[item[0]] = dict(zip(invoice_fields, item[1:]))

    # registration to list of registrants mapping
    reg8n_to_reg7n_dict = {}
    for k, v in reg7n_to_reg8n_dict.items():
        reg8n_to_reg7n_dict.setdefault(v, []).append(k)

    if sort_field in ('first_name', 'last_name'):
        # let registrants without names sink dowm to the bottom
        regisrants_noname = registrants.filter(
            last_name='', first_name='').select_related('user').order_by('id')

        registrants_withname = registrants.exclude(
            last_name='', first_name='').select_related('user').order_by(sort_field)

        c = itertools.chain(registrants_withname, regisrants_noname)
        registrants = [r for r in c]
    else:
        registrants = registrants.order_by(sort_field).select_related('user')

    if roster_fields_dict:
        for registrant in registrants:
            # assign custom form roster_field_list (if any) to registrants
            key = str(reg_form_entries_dict[registrant.id])
            if key in roster_fields_dict:
                registrant.roster_field_list = roster_fields_dict[key]

    num_registrants_who_paid = 0
    num_registrants_who_owe = 0

    for registrant in registrants:
        # assign pricing title to the registrants
        key = reg7n_to_pricing_dict[registrant.id]
        if key not in pricing_titles_dict:
            if reg7n_to_reg8n_dict[registrant.id] in reg8n_to_pricing_dict:
                key = reg8n_to_pricing_dict[reg7n_to_reg8n_dict[registrant.id]]
        if key in pricing_titles_dict:
            registrant.price_title = pricing_titles_dict[key]
        else:
            registrant.price_title = 'Untitled'

        # assign invoice dict
        key = reg7n_to_reg8n_dict[registrant.id]
        if key in reg8n_to_invoice_dict:
            registrant.invoice_dict = reg8n_to_invoice_dict[key]
            if registrant.invoice_dict['balance'] <= 0:
                num_registrants_who_paid += 1
            else:
                num_registrants_who_owe += 1

    for registrant in registrants:
        # assign additional registrants
        registrant.additionals = []
        key = reg7n_to_reg8n_dict[registrant.id]
        if reg8n_to_reg7n_dict[key]:
            additional_ids = [id for id in reg8n_to_reg7n_dict[key]]
            additional_ids.remove(registrant.id)
            if additional_ids:
                for r in registrants:
                    if r.id in additional_ids:
                        registrant.additionals.append(r)

    # assign addons
    addon_total_sum = Decimal('0')
    if has_addons:
        for registrant in registrants:
            if registrant.is_primary:
                registrant.addons, registrant.addons_amount = registrant.registration.get_addons_with_amount()
                if registrant.addons_amount:
                    addon_total_sum += registrant.addons_amount

    total_sum = float(0)
    balance_sum = float(0)

    # Get the total_sum and balance_sum.
    totals_d = registrations.aggregate(
        total_sum=Sum('invoice__total'), balance_sum=Sum('invoice__balance'))
    total_sum = totals_d['total_sum']
    balance_sum = totals_d['balance_sum']

    EventLog.objects.log(instance=event)

    return render_to_resp(request=request, template_name=template_name, context={
        'event': event,
        'use_badges': settings.USE_BADGES,
        'registrants': registrants,
        'balance_sum': balance_sum,
        'total_sum': total_sum,
        'num_registrants_who_paid': num_registrants_who_paid,
        'num_registrants_who_owe': num_registrants_who_owe,
        'roster_view': roster_view,
        'sort_order': sort_order,
        'sort_type': sort_type,
        'has_addons': has_addons,
        'discount_available': discount_available,
        'addon_total_sum': addon_total_sum,
        'total_checked_in': total_checked_in,
        'payment_required': payment_required,
        'checked_in_only': checked_in_only})


@is_enabled('events')
@login_required
def set_current_check_in(request, event_id):
    """Set current Event to check in registrants"""
    event = get_object_or_404(Event.objects.get_all(), pk=event_id)

    if not has_view_perm(request.user, 'events.view_event', event):
        raise Http403

    event.set_check_in(request)
    return HttpResponseRedirect(reverse('event', args=([event_id])))

@is_enabled('events')
@login_required
def digital_check_in(request, registrant_id, template_name='events/reg8n/checkin.html'):
    """
    Check in a registrant (To be used with QR code scan).
    """
    if not has_perm(request.user, 'events.view_registrant'):
        raise Http403

    registrant = get_object_or_404(Registrant, pk=registrant_id)
    error_message = None
    event = registrant.registration.event

    # If not yet checked into parent event, check in.
    # This also applies to single meeting events.
    check_in = not error_message and not registrant.checked_in

    # If this event doesn't have child events,
    # or nested events is not enabled and the
    # registrant is already checked in, check out.
    check_out = registrant.checked_in and registrant.check_out_enabled

    name = registrant.get_name()
    if check_in or check_out:
        try:
            registrant.check_in_or_out(check_in)
            messages.add_message(
                request,
                messages.SUCCESS,
                _(f"{name} checked {'in to ' if check_in else 'out of '} {event.title}"),
            )
        except Exception as e:
            error_message = e.args[0]
            messages.add_message(request, messages.ERROR, error_message)

    confirm_session_check_in = False
    form = None
    if registrant.should_check_in_to_sub_event:
        # Try to get check in for registrant.
        # Check in registrant if successful (display error if fails)
        child_event, error_level, error_message = registrant.try_get_check_in_event(request)
        if child_event:
            child_event.check_in()
            messages.add_message(request, messages.SUCCESS, _(f"{name} checked in to {child_event.child_event.title}"))
            confirm_session_check_in = child_event.child_event.title

        # Show reminders to switch session if applicable. Include link to use form to switch sessions.
        current_check_in = Event.objects.get(pk=request.session.get("current_checkin")) if request.session.get("current_checkin") else None
        available_sessions = event.sessions_availble_to_switch_to(request)
        if current_check_in and current_check_in.should_show_check_in_reminder and available_sessions:
            reminder_url = f"{reverse('event.digital_check_in', args=([registrant_id]))}?show_reminder=True"
            reminder_message = _(
                f"{current_check_in.title} started more than " +
                f"{current_check_in.check_in_reminders} minutes ago. " +
                f"<a class='alert-link' href={reminder_url}> Do you want to switch sessions? </a>"
                )
            messages.add_message(request, messages.WARNING, reminder_message)

        # Add form to allow user to switch event to check registrants in to
        # Do this when there's an error since this indicates the user might have
        # the wrong event set.
        if available_sessions and (error_message and error_level == messages.ERROR or request.GET.get("show_reminder")):
            # Display the reminder message instead of any other error messages if applicable.
            if request.GET.get("show_reminder") and current_check_in:
                error_message = _(f"{current_check_in.title} started more than " +
                                f"{current_check_in.check_in_reminders} minutes ago. ")
            form = EventCheckInForm(event=event, request=request)

    # Switch event to check-in registrants
    if request.POST:
        update_form = EventCheckInForm(event, request, request.POST)
        if update_form.is_valid():
            # Clear previous messages. There's no other way to do this than to
            # consume each message.
            list(messages.get_messages(request))

            # Set check in to the event selected and redirect. This will attempt to check the
            # registrant in to the selected event and will allow the authenticated user to
            # continue to check in users to that event.
            checkin_event = update_form.cleaned_data.get('event')
            checkin_event.set_check_in(request)

        return HttpResponseRedirect(reverse('event.digital_check_in', args=([registrant_id])))

    return render_to_resp(request=request, template_name=template_name, context={
        'registrant': registrant,
        'parent_event': event,
        'form': form,
        'error': error_message,
        'confirm_session_check_in': confirm_session_check_in,
        'is_session_set': request.session.get('current_checkin', False) != False
    })

@csrf_exempt
@login_required
def registrant_check_in(request):
    """
    Check in or uncheck in a registrant.
    """
    if not has_perm(request.user, 'events.view_registrant'):
        raise Http403

    response_d = {'error': True}
    if request.method == 'POST':
        registrant_id = request.POST.get('id', None)
        checked_in = request.POST.get('checked_in', None)
        checked_out = request.POST.get('checked_out', None)
        # Confusing! - here the child_event should be named as child_event_registrant to avoid the confusion
        child_event = request.POST.get('child_event', None)
        if registrant_id:
            registrant_id = int(registrant_id)
            if not child_event:
                [registrant] = Registrant.objects.filter(id=registrant_id)[:1] or [None]
            else:
                child_event = int(child_event)
                registrant = RegistrantChildEvent.objects.filter(pk=child_event).first()

            if registrant:
                if checked_in == 'true':
                    if not registrant.checked_in:
                        registrant.checked_in = True
                        registrant.checked_in_dt = timezone.now()
                        registrant.save()
                        if child_event:
                            # nested events don't have checked_out enabled, assign credits now
                            # the registrant here is an instance of RegistrantChildEvent
                            registrant.child_event.assign_credits(registrant.registrant)
                    response_d['checked_in_dt'] = registrant.checked_in_dt
                    if isinstance(response_d['checked_in_dt'], datetime):
                        response_d['checked_in_dt'] = date_format(response_d['checked_in_dt'], "SHORT_DATETIME_FORMAT")
                elif checked_in == 'false':
                    if registrant.checked_in:
                        registrant.checked_in = False
                        registrant.save()
                        # Drop credits if check-in is reversed
                        if child_event:
                            RegistrantCredits.objects.filter(
                                        registrant=registrant.registrant,
                                        event=registrant.child_event).delete()
                        else:
                            RegistrantCredits.objects.filter(
                                registrant=registrant,
                                event=registrant.event).delete()
                    response_d['checked_in_dt'] = ''

                if checked_out == 'true':
                    if registrant.checked_in and not registrant.checked_out:
                        registrant.checked_out = True
                        registrant.checked_out_dt = timezone.now()
                        registrant.save()
                        # single event has checked_out enabled
                        # if single_event has credits configured, assign credits
                        registrant.event.assign_credits(registrant)
                    response_d['checked_out_dt'] = registrant.checked_out_dt
                    if isinstance(response_d['checked_out_dt'], datetime):
                        response_d['checked_out_dt'] = date_format(response_d['checked_out_dt'], "SHORT_DATETIME_FORMAT")
                elif checked_out == 'false':
                    if registrant.checked_out:
                        registrant.checked_out = False
                        registrant.save()
                    response_d['checked_out_dt'] = ''

                response_d['error'] = False

    return HttpResponse(json.dumps(response_d), content_type="text/plain")


@is_enabled('events')
@login_required
def registrant_details(request, id=0, hash='', template_name='events/registrants/details.html'):
    registrant = get_object_or_404(Registrant, pk=id)

    if has_perm(request.user,'registrants.view_registrant',registrant):
        EventLog.objects.log(instance=registrant)

        return render_to_resp(request=request, template_name=template_name,
            context={'registrant': registrant})
    else:
        raise Http403


@is_enabled('events')
@login_required
def event_badges(request, event_id=0, template_name='events/badges.html'):
    event = get_object_or_404(Event, pk=event_id)

    if not settings.USE_BADGES:
        raise Http404

    if not (has_perm(request.user, 'events.view_registrant') or \
            has_perm(request.user,'events.change_event', event)):
        raise Http403

    #registrations = event.registration_set.all()
    registrants = list()
    current_batch = list()
    payment_required = event.registration_configuration.payment_required

    # a list of registrants that are not cancelled.
    registrants_qry = Registrant.objects.filter(
                            registration__event_id=event.id,
                            registration__canceled=False,
                            cancel_dt__isnull=True)
    # if payment is required, make sure they're paid
    if payment_required:
        registrants_qry = registrants_qry.filter(
            Q(registration__invoice=None) | Q(registration__invoice__balance=0))

    # sort by name - last name, first name
    registrants_qry = registrants_qry.order_by('last_name', 'first_name')

    for registrant in registrants_qry:                  
        has_max_badges_per_page = len(current_batch) == 3

        if not has_max_badges_per_page:
            current_batch.append(registrant)
        if has_max_badges_per_page:
            registrants.append({'registrants': current_batch.copy()})
            current_batch = [registrant]

    if current_batch:
        registrants.append({'registrants': current_batch.copy()})

    return render_to_resp(request=request, template_name=template_name,
        context={
            'registrants': registrants,
            'event': event,
        })


@is_enabled('events')
@login_required
def registrant_badge(request, registrant_id=0, template_name='events/badges.html'):
    registrant = get_object_or_404(Registrant, pk=registrant_id)

    if not settings.USE_BADGES:
        raise Http404

    if registrant.cancel_dt:
        raise Http404

    event = registrant.registration.event

    if event.registration_configuration.payment_required and registrant.registration.not_paid():
        raise Http404

    if not has_perm(request.user,'registrants.view_registrant', registrant):
        if registrant.user != request.user:
            raise Http403


    registrants = [
        {'registrants': [registrant]},
    ]

    return render_to_resp(request=request, template_name=template_name,
        context={
            'registrants': registrants,
            'event': event,
        })


@is_enabled('events')
@login_required
def sample_certificate(request, event_id=0):
    """Sample certificate for Event"""
    event = get_object_or_404(Event, pk=event_id)

    if not request.user.is_superuser or not has_perm(request.user,'events.view_event', event):
        raise Http403

    sub_event_credits = list()
    credit_event = event # event to use for getting sample credits (single event certificates)
    for child_event in event.child_events:
        if child_event.possible_cpe_credits:
            credit_event = child_event
            # List of credits by sub-event (symposium certificates)
            sub_event_credits.append({
                'event_code': child_event.event_code,
                'title': child_event.title,
                'credits': child_event.possible_cpe_credits,
                'irs_credits': 5.0,
                'alternate_ceu': '123423423487'
            })

    credits_by_sub_events = {date_format(timezone.now(), "DATE_FORMAT"): sub_event_credits}

    registrant = {
        'event': event,
        'first_name': get_setting('site', 'global', 'admincontactname') + ' Sample Certificate',
        'license_number': 123456789,
        'license_state': 'TX',
        'ptin': 987654321,
        'event_dates_display': event.event_dates_display,
        'possible_cpe_credits': credit_event.possible_cpe_credits,
        'credits_earned': credit_event.possible_cpe_credits,
        'irs_credits_earned': 5.0,
        'credits_by_sub_event': credits_by_sub_events,
        'possible_credits_by_code': credit_event.possible_credits_by_code,
        'credits_earned_by_code': credit_event.possible_credits_by_code
    }
    template_name = event.get_certificate_template()

    return render_to_resp(request=request, template_name=template_name,
        context={
            'registrant': registrant,
            'site_name': get_setting('site', 'global', 'sitedisplayname'),
            'address': get_setting('site', 'global', 'sitemailingaddress'),
            'phone': get_setting('site', 'global', 'sitephonenumber'),
        })

@is_enabled('events')
@login_required
def registrant_certificate(request, registrant_id=0):
    registrant = get_object_or_404(Registrant, pk=registrant_id)

    if not has_perm(request.user,'registrants.view_registrant', registrant):
        if not (registrant.user and registrant.user == request.user):
            raise Http403

    template_name = registrant.event.get_certificate_template()

    return render_to_resp(request=request, template_name=template_name,
        context={
            'registrant': registrant,
            'site_name': get_setting('site', 'global', 'sitedisplayname'),
            'address': get_setting('site', 'global', 'sitemailingaddress'),
            'phone': get_setting('site', 'global', 'sitephonenumber'),
        })


@is_enabled('events')
@login_required
def registrant_file(request, id):
    """
    Returns a file uploaded by registrant.
    """
    import mimetypes

    field_entry = get_object_or_404(CustomRegFieldEntry, pk=id)
    custom_reg_form_entry = field_entry.entry
    registrant = custom_reg_form_entry.registrants.first()

    if not has_perm(request.user,'events.view_registrant', registrant):
        raise Http403

    base_name = os.path.basename(field_entry.value)
    mime_type = mimetypes.guess_type(base_name)[0]

    if not mime_type:
        raise Http404

    if not default_storage.exists(field_entry.value):
        raise Http404

    EventLog.objects.log()

    with default_storage.open(field_entry.value) as f:
        response = HttpResponse(f, content_type=mime_type)
        response['Content-Disposition'] = f'filename="{base_name}"'
        return response

@is_enabled('events')
def registration_confirmation(request, id=0, reg8n_id=0, hash='', guid='',
    template_name='events/reg8n/register-confirm.html'):
    """
    Registration information.
    Any registrant (belonging to this registration)
    or administrator can see the entire registration.
    """
    event = get_object_or_404(Event, pk=id)
    registrant_hash = hash
    is_registrant = False

    if reg8n_id:
        if request.user.is_authenticated:
            registration = get_object_or_404(Registration, event=event, pk=reg8n_id)
            is_permitted = has_perm(request.user, 'events.view_registration', registration)
            is_registrant = registration.registrant_set.filter(user=request.user).exists()

            if not any((is_permitted, is_registrant)):
                if not registration.allow_adjust_invoice_by(request.user):
                    raise Http403

        else:
            if guid:
                registration = get_object_or_404(Registration, event=event, pk=reg8n_id, guid=guid)
            else:
                raise Http403
        registrant = registration.registrant

    elif registrant_hash:
        # hash url is no longer supported, redirect them accordingly
        if not request.user.is_authenticated:
            msg_string = _("This registration URL is no longer supported following a security update. Your registration has not been canceled. Please log in to access your event registration, or contact your event organizer for assistance.")
            messages.add_message(request, messages.WARNING, msg_string)
            redirect_url = reverse('event', args=(id,))
        else:
            # user is logged in
            registrant = Registrant.objects.filter(user=request.user, registration__event=event).first()
            if registrant and registrant.hash == registrant_hash:
                redirect_url = reverse('event.registration_confirmation', args=[event.id, registrant.registration.id])
            else:
                if request.user.is_superuser:
                    msg_string = _("This registration URL is no longer supported following a security update. Please search the Registrants list to find this registration.")
                    redirect_url = reverse('event.registrant.search', args=[event.id])
                else:
                    msg_string = _("This registration URL is no longer supported following a security update. Please contact your event organizer.")
                    redirect_url = reverse('profile', args=[request.user.username])
                messages.add_message(request, messages.WARNING, msg_string)
        return HttpResponseRedirect(redirect_url)
        # # not real time index, pull directly from db
        # #sqs = SearchQuerySet()
        # #sqs = sqs.models(Registrant)
        # #sqs = sqs.filter(event_pk=event.pk)
        # #sqs = sqs.auto_query(sqs.query.clean(registrant_hash))
        # sqs = Registrant.objects.filter(registration__event=event)
        # sqs = sqs.order_by("-update_dt")
        #
        # # find the match - the for loop might be heavy. maybe add hash field later
        # registrant = None
        # for reg in sqs:
        #     if reg.hash == registrant_hash:
        #         registrant = reg
        #         break
        # if not registrant:
        #     raise Http404
        #
        # try:
        #     #registrant = sqs[0].object
        #     registration = registrant.registration
        # except:
        #     raise Http404
    else:
        raise Http404

    registrants = registration.registrant_set.all().order_by('id')
    registrants_count = registration.registrant_set.count()
    addons = registration.regaddon_set.all().order_by('id')

    for registrant in registrants:
        #registrant.assign_mapped_fields()
        if registrant.custom_reg_form_entry:
            registrant.name = str(registrant.custom_reg_form_entry)
        else:
            if registrant.first_name or registrant.last_name:
                registrant.name = ' '.join([registrant.first_name, registrant.last_name])
    EventLog.objects.log(instance=registration)

    return render_to_resp(request=request, template_name=template_name,
        context={
        'event':event,
        'registrant':registrant,
        'registration':registration,
        'registrants': registrants,
        'registrants_count': registrants_count,
        'addons': addons,
        'guid': guid,
        'is_registrant': is_registrant,
        'use_badges': settings.USE_BADGES,
        })


@login_required
def message_add(request, event_id, form_class=MessageAddForm, template_name='events/message/add.html'):
    from tendenci.apps.emails.models import Email
    event = get_object_or_404(Event, pk=event_id)
    if not has_perm(request.user,'events.change_event',event): raise Http403

    if request.method == "POST":
        email = Email()
        form = form_class(event.id, request.POST, instance=email)

        if form.is_valid():

            email.sender = get_setting('site', 'global', 'siteemailnoreplyaddress')

            email.sender_display = email.sender_display or request.user.get_full_name()
            email.reply_to =  email.reply_to or request.user.email
            email.recipient = request.user.email
            email.content_type = "html"
            email.save(request.user)
            subject = email.subject

            # replace relative to absolute urls
            site_url = get_setting('site', 'global', 'siteurl')
            email.body = email.body.replace("src=\"/", "src=\"%s/" % site_url)
            email.body = email.body.replace("href=\"/", "href=\"%s/" % site_url)

            registrant_kwargs = {}
            registrant_kwargs['payment_status'] = form.cleaned_data['payment_status']
            total_sent = email_registrants(event, email, **registrant_kwargs)

            if total_sent > 0:
                registrant_kwargs['summary'] = '<font face=""Arial"" color=""#000000"">'
                registrant_kwargs['summary'] += 'Emails sent as a result of Calendar Event Notification</font><br><br>'
                registrant_kwargs['summary'] += '<font face=""Arial"" color=""#000000"">'
                registrant_kwargs['summary'] += '<br><br>Email Sent Appears Below in Raw Format'
                registrant_kwargs['summary'] += '</font><br><br>'
                registrant_kwargs['summary'] += email.body

                # send summary
                email.subject = 'SUMMARY: %s' % email.subject
                email.body = registrant_kwargs['summary']
                email.recipient = request.user.email
                email.send()

                # send another copy to the site webmaster
                email.recipient = get_setting('site', 'global', 'sitewebmasteremail')
                if email.recipient:
                    email.subject = 'WEBMASTER SUMMARY: %s' % email.subject
                    email.body = '<h2>Site Webmaster Notification of Calendar Event Send</h2>%s' % email.body
                    email.send()

                EventLog.objects.log(instance=email)
                msg_string = 'Successfully sent email "{}" to event registrants for event "{}".'.format(subject, event.title)
                messages.add_message(request, messages.SUCCESS, msg_string)
            else:
                msg_string = 'No registrants found for event "{}".'.format(event.title)
                if registrant_kwargs['payment_status'] and registrant_kwargs['payment_status'] != 'all':
                    msg_string = 'No registrants found for event "{}" with payment status "{}".'.format(event.title, registrant_kwargs['payment_status'])
                messages.add_message(request, messages.WARNING, msg_string)

            return HttpResponseRedirect(reverse('event', args=([event_id])))

    else:
        defaultsubject = render_to_string(template_name='events/message/subject-text.txt', context={'event': event},
            request=request)
        openingtext = render_to_string(template_name='events/message/opening-text.txt', context={'event': event},
            request=request)
        reply_to = event.registration_configuration.reply_to or request.user.email
        form = form_class(event.id, initial={'subject':defaultsubject, 'body': openingtext,
                                             'reply_to': reply_to,
                                             'sender_display': get_setting('site', 'global', 'sitedisplayname')})

    return render_to_resp(request=request, template_name=template_name,context={
        'event':event,
        'form': form
        })


@login_required
def edit_email(request, event_id, form_class=EmailForm, template_name='events/edit_email.html'):
    event = get_object_or_404(Event, pk=event_id)
    if not has_perm(request.user,'events.change_event',event): raise Http403

    reg_conf = event.registration_configuration
    email = reg_conf.email

    if request.method == "POST":
        form = form_class(request.POST, instance=email)
        if form.is_valid():
            email = form.save(commit=False)
            if not 'load base_filters' in email.body:
                email.body = '{% load base_filters %}\n' + email.body
            if not email.id:
                email.creator = request.user
                email.creator_username = request.user.username

            email.owner = request.user
            email.owner_username = request.user.username
            email.save()

            if not reg_conf.email:
                reg_conf.email = email
                reg_conf.save()
            msg_string = 'Successfully saved changes.'
            messages.add_message(request, messages.SUCCESS, _(msg_string))

            if request.POST.get('submit', '') == 'Save & Test':
                registrants = None
                if email.body.find('{{ qr_code }}') != -1:
                    registrant = Registrant.objects.filter(
                                    user=request.user,
                                    registration__event=event).first()
                    if registrant:
                        registrants = [registrant]
                        email.body = replace_qr_code(email.body)
                email = render_event_email(event, email, registrants=registrants)
                site_url = get_setting('site', 'global', 'siteurl')
                email.recipient = request.user.email
                email.subject = "Reminder: %s" % email.subject
                email.body = convert_absolute_urls(email.body, site_url)
                email.send()

                messages.add_message(request, messages.SUCCESS, _('Successfully sent a test email.'))

    else:
        if not email:
            openingtext = get_default_reminder_template(event)
            [organizer] = Organizer.objects.filter(event=event)[:1] or [None]
            form = form_class(initial={
                                     'subject': '{{ event_title }}',
                                     'body': openingtext,
                                     'reply_to': organizer and organizer.user
                                      and organizer.user.email or request.user.email,
                                     'sender_display': organizer and organizer.name})
        else:
            form = form_class(instance=email)

    return render_to_resp(request=request, template_name=template_name,context={
        'event':event,
        'form': form
        })


@is_enabled('events')
def registrant_export(request, event_id, roster_view=''):
    """
    Export all registration for a specific event
    """
    event = get_object_or_404(Event, pk=event_id)

    # if they can edit it, they can export it
    if not has_perm(request.user,'events.change_event',event):
        raise Http403

    import xlwt
    from collections import OrderedDict
    from decimal import Decimal

    # create the excel book and sheet
    book = xlwt.Workbook(encoding='utf8')
    sheet = book.add_sheet('Registrants')

    if roster_view == 'non-paid':
        registrants = event.registrants(with_balance=True)
        file_name = event.title.strip().replace(' ','-')
        file_name = 'Event-%s-Non-Paid.xls' % re.sub(r'[^a-zA-Z0-9._]+', '', file_name)
    elif roster_view == 'paid':
        registrants = event.registrants(with_balance=False)
        file_name = event.title.strip().replace(' ','-')
        file_name = 'Event-%s-Paid.xls' % re.sub(r'[^a-zA-Z0-9._]+', '', file_name)
    else:
        registrants = event.registrants()
        file_name = event.title.strip().replace(' ','-')
        file_name = 'Event-%s-Total.xls' % re.sub(r'[^a-zA-Z0-9._]+', '', file_name)

    # the key is what the column will be in the
    # excel sheet. the value is the database lookup
    # Used OrderedDict to maintain the column order
    registrant_mappings = OrderedDict([
        ('first_name', 'first_name'),
        ('last_name', 'last_name'),
        ('phone', 'phone'),
        ('email', 'email'),
        ('position_title', 'position_title'),
        ('registration_id', 'registration__pk'),
        ('price type', 'registration__reg_conf_price__title'),
        ('invoice_id', 'registration__invoice__pk'),
        ('registration price', 'registration__amount_paid'),
        ('payment method', 'registration__payment_method__machine_name'),
        ('balance', 'registration__invoice__balance'),
        ('company', 'company_name'),
        ('address', 'address'),
        ('city', 'city'),
        ('state', 'state'),
        ('zip', 'zip'),
        ('country', 'country'),
        ('date', 'create_dt'),
    ])
    registrant_lookups = list(registrant_mappings.values())

    # Append the heading to the list of values that will
    # go into the excel sheet
    values_list = []
    values_list.insert(0, list(registrant_mappings.keys()))

    # excel date styles
    balance_owed_style = xlwt.easyxf('font: color-index red, bold on')
    default_style = xlwt.Style.default_style
    datetime_style = xlwt.easyxf(num_format_str='mm/dd/yyyy hh:mm')
    date_style = xlwt.easyxf(num_format_str='mm/dd/yyyy')

#    if registrations:
#        # bulk of the work happens here
#        # loop through all the registrations and append the output
#        # of values_list django method to the values_list list
#        for registration in registrations:
#            registrants = registration.registrant_set.all()
#            registrants = registrants.exclude(cancel_dt__isnull=False)
#            registrants = registrants.values_list(*registrant_lookups)
#            for registrant in registrants:
#                values_list.append(registrant)

    for registrant in registrants.values_list(*registrant_lookups):
        values_list.append(registrant)

    # Write the data enumerated to the excel sheet
    for row, row_data in enumerate(values_list):
        for col, val in enumerate(row_data):
            # styles the date/time fields
            if isinstance(val, datetime):
                style = datetime_style
            elif isinstance(val, date):
                style = date_style
            else:
                style = default_style

            # style the invoice balance column
            if col == 7:
                balance = val
                if not val:
                    balance = 0
                if val is None:
                    balance = 0
                if isinstance(balance,Decimal) and balance > 0:
                    style = balance_owed_style

            sheet.write(row, col, val, style=style)

    EventLog.objects.log(instance=event)

    response = HttpResponse(content_type='application/vnd.ms-excel')
    response['Content-Disposition'] = 'attachment; filename="%s"' % file_name
    book.save(response)
    return response


@is_enabled('events')
def registrant_export_with_custom(request, event_id, roster_view=''):
    """
    Export all registration for a specific event with or without custom registration forms
    """
    event = get_object_or_404(Event, pk=event_id)

    # if they can view registrants or edit the event, they can export it
    if not (has_perm(request.user, 'events.view_registrant') or
             has_perm(request.user, 'events.change_event', event)):
        raise Http403

    # create the excel book and sheet
    book = xlwt.Workbook(encoding='utf8')
    sheet = book.add_sheet('Registrants')

    # excel date styles
    styles = {
        'balance_owed_style': xlwt.easyxf('font: color-index red, bold on'),
        'default_style': xlwt.Style.default_style,
        'datetime_style': xlwt.easyxf(num_format_str='mm/dd/yyyy hh:mm'),
        'date_style': xlwt.easyxf(num_format_str='mm/dd/yyyy')
    }

    if roster_view == 'non-paid':
        registrants = event.registrants(with_balance=True)
        file_name = event.title.strip().replace(' ', '-')
        file_name = 'Event-%s-Non-Paid.xls' % re.sub(r'[^a-zA-Z0-9._]+', '', file_name)
    elif roster_view == 'paid':
        registrants = event.registrants(with_balance=False)
        file_name = event.title.strip().replace(' ', '-')
        file_name = 'Event-%s-Paid.xls' % re.sub(r'[^a-zA-Z0-9._]+', '', file_name)
    else:
        registrants = event.registrants()
        file_name = event.title.strip().replace(' ', '-')
        file_name = 'Event-%s-Total.xls' % re.sub(r'[^a-zA-Z0-9._]+', '', file_name)

    from collections import namedtuple

    # the key is what the column will be in the
    # excel sheet. the value is the database lookup
    # Used OrderedDict to maintain the column order
    registrant_mappings = OrderedDict([
        ('first_name', 'first_name'),
        ('last_name', 'last_name'),
        ('phone', 'phone'),
        ('email', 'email'),
        ('position_title', 'position_title'),
        ('company', 'company_name'),
        ('address', 'address'),
        ('city', 'city'),
        ('state', 'state'),
        ('zip', 'zip'),
        ('country', 'country'),
        ('meal_option', 'meal_option'),
        ('comments', 'comments'),
        ('date', 'create_dt'),
        ('registration_id', 'registration__pk'),
        ('addons', 'registration__addons_added'),
        ('is_primary', 'is_primary'),
        ('amount', 'amount'),
        ('price type', 'pricing__title'),
        ('invoice_id', 'registration__invoice__pk'),
        ('registration price', 'registration__invoice__total'),
        ('payment method', 'registration__payment_method__machine_name'),
        ('balance', 'registration__invoice__balance'),
    ])

    if not registrants.exclude(meal_option='').exists():
        # remove meal_option if the field is empty for every registrant
        del registrant_mappings['meal_option']

    RegistrantTuple = namedtuple('Registrant', list(registrant_mappings.values()))

    registrant_lookups = list(registrant_mappings.values())

    # Append the heading to the list of values that will
    # go into the excel sheet
    values_list = []

    # registrants with regular reg form
    non_custom_registrants = registrants.filter(custom_reg_form_entry=None)
    non_custom_registrants = non_custom_registrants.values('pk', 'user_id', *registrant_lookups)
    if non_custom_registrants:
        values_list.insert(0, list(registrant_mappings.keys()) + ['is_paid', 'primary_registrant'])

        for registrant_dict in non_custom_registrants:
            if registrant_dict['user_id']:
                user = User.objects.get(id=registrant_dict['user_id'])
                if hasattr(user, 'profile'):
                    profile = user.profile
                    registrant_dict['address'] = registrant_dict['address'] or profile.address
                    registrant_dict['city'] = registrant_dict['city'] or profile.city
                    registrant_dict['state'] = registrant_dict['state'] or profile.state
                    registrant_dict['zip'] = registrant_dict['zip'] or profile.zipcode
                    registrant_dict['country'] = registrant_dict['country'] or profile.country


            is_paid = False
            primary_registrant = '-- N/A ---'

            # update registrant values
            if not registrant_dict['is_primary']:

                is_paid = (registrant_dict['registration__invoice__balance'] == 0)
                primary_registrant = Registrant.objects.get(pk=registrant_dict['pk'])

                registrant = Registrant.objects.get(pk=registrant_dict['pk'])
                primary_registrant = registrant.registration.registrant

                if primary_registrant:
                    primary_registrant = '{} {}'.format(primary_registrant.first_name, primary_registrant.last_name)

                registrant_dict['registration__invoice__total'] = 0
                registrant_dict['registration__invoice__balance'] = 0

            del registrant_dict['pk']
            del registrant_dict['user_id']

            # keeps order of values
            registrant_tuple = RegistrantTuple(**registrant_dict)

            values_list.append(tuple(registrant_tuple) + (is_paid, primary_registrant))

        values_list.append(['\n'])

    # Write the data enumerated to the excel sheet
    balance_index = 17
    start_row = 0
    render_registrant_excel(sheet, values_list, balance_index, styles, start=start_row)
    start_row += len(values_list)

    # ***now check for the custom registration forms***
    custom_reg_exists = Registrant.objects.filter(
        registration__event=event).exclude(custom_reg_form_entry=None).exists()

    if custom_reg_exists:
        # get a list of custom registration forms
        sql = """
            SELECT form_id
            FROM events_customregformentry
            WHERE id IN (
                SELECT custom_reg_form_entry_id
                FROM events_registrant
                WHERE (custom_reg_form_entry_id is not NULL)
                AND registration_id IN (
                    SELECT id FROM events_registration
                    WHERE event_id=%d))
            ORDER BY id
        """  % event.id
        cursor = connection.cursor()
        cursor.execute(sql)
        rows = cursor.fetchall()
        # list of form ids
        form_ids = list({row[0] for row in rows})

        # remove some fields from registrant_mappings because they are
        # stored in the field entries
        fields_to_remove = ['first_name', 'last_name', 'phone',
                            'email', 'company', 'address', 'city',
                            'state', 'zip', 'country', 'comments']
        for field in fields_to_remove:
            del registrant_mappings[field]

        registrant_lookups = list(registrant_mappings.values())
        registrant_lookups.append('custom_reg_form_entry')

        CustomRegistrantTuple = namedtuple('CustomRegistrant', list(registrant_mappings.values()))

        site_url = get_setting('site', 'global', 'siteurl')
        # loop through all custom registration forms
        for form_id in form_ids:
            rows_list = []
            custom_reg_form = CustomRegForm.objects.get(id=form_id)

            # get a list of fields in the type (id, label) and store in
            # an ordered dict
            fields = CustomRegField.objects.filter(
                form=custom_reg_form).order_by('position').values_list('id', 'label')

            fields_dict = OrderedDict(fields)
            # field header row - all the field labels in the form + registrant_mappings.keys
            labels = list(fields_dict.values())
            labels.extend(list(registrant_mappings.keys()))

            rows_list.append([custom_reg_form.name])
            rows_list.append(labels)

            # get the registrants for this form
            custom_registrants = registrants.filter(custom_reg_form_entry__form=custom_reg_form)
            custom_registrants = custom_registrants.values(*registrant_lookups)
            for registrant in custom_registrants:
                entry_id = registrant.pop('custom_reg_form_entry')

                if not registrant['is_primary']:
                    registrant['registration__invoice__total'] = 0
                    registrant['registration__invoice__balance'] = 0

                # keep the order of the values in the registrant dict
                registrant_tuple = CustomRegistrantTuple(**registrant)

                custom_reg_field_entries = CustomRegFieldEntry.objects.filter(
                    entry_id=entry_id,
                    field_id__in=fields_dict.keys()
                    ).select_related().values_list(
                        'field_id',
                        'value',
                        'field__field_type',
                        'id'
                    )
                entry_rows = []
                for field_entry in custom_reg_field_entries:
                    value = field_entry[1]
                    if value and field_entry[2] == 'FileField':
                        file_url = reverse('event.registrant_file', args=[field_entry[3]])
                        value = site_url + file_url
                    entry_rows.append((field_entry[0], value))
                values_dict = dict(entry_rows)
                custom_values_list = []
                for field_id in fields_dict:
                    custom_values_list.append(values_dict.get(field_id, ''))

                custom_values_list.extend(registrant_tuple)

                rows_list.append(custom_values_list)
            rows_list.append(['\n'])

            balance_index = len(fields_dict) + len(registrant_lookups) - 1

            # write to spread sheet
            render_registrant_excel(sheet, rows_list, balance_index, styles, start=start_row)
            start_row += len(rows_list)

    EventLog.objects.log(instance=event)

    response = HttpResponse(content_type='application/vnd.ms-excel')
    response['Content-Disposition'] = 'attachment; filename="%s"' % file_name
    book.save(response)
    return response


@is_enabled('events')
@login_required
def delete_speaker(request, id):
    """
        This delete is designed based on the add and edit view where
        a speaker is considered to only be a speaker for a single event.
    """
    if not has_perm(request.user,'events.delete_speaker'):
        raise Http403

    speaker = get_object_or_404(Speaker, id = id)
    event = speaker.event.all()[0]
    msg_string = 'Successfully deleted %s' % str(speaker)
    messages.add_message(request, messages.SUCCESS, _(msg_string))

    speaker.delete()

    return redirect('event', id=event.id)


#@is_enabled('events')
#@login_required
#def delete_group_pricing(request, id):
#    if not has_perm(request.user,'events.delete_registrationconfiguration'):
#        raise Http403
#
#    gp = get_object_or_404(GroupRegistrationConfiguration, id = id)
#    event = Event.objects.get(registration_configuration=gp.config)
#    msg_string = 'Successfully deleted Group Pricing for %s' % gp
#    messages.add_message(request, messages.SUCCESS, _(msg_string))
#
#    gp.delete()
#
#    return redirect('event', id=event.id)


#@is_enabled('events')
#@login_required
#def delete_special_pricing(request, id):
#    if not has_perm(request.user,'events.delete_registrationconfiguration'):
#        raise Http403
#
#    s = get_object_or_404(SpecialPricing, id = id)
#    event = Event.objects.get(registration_configuration=s.config)
#    msg_string = 'Successfully deleted Special Pricing for %s' % s
#    messages.add_message(request, messages.SUCCESS, _(msg_string))
#
#    s.delete()
#
#    return redirect('event', id=event.id)


@is_enabled('events')
@login_required
def copy(request, id):
    if not has_perm(request.user, 'events.add_event'):
        raise Http403

    copy_child_events = request.GET.get('include_sub-events', 'false').lower() == 'true'
    event = get_object_or_404(Event, id=id)
    new_event = copy_event(event, request.user, should_copy_child_events=copy_child_events)

    EventLog.objects.log(instance=new_event)
    msg_string = 'Sucessfully copied Event: %s.<br />Edit the new event (set to <strong>private</strong>) below.' % str(new_event)
    if copy_child_events:
        msg_string += f'<br />Sub-events copied can be accessed through the Sub-Event(s) tab when editing the event.'

    messages.add_message(request, messages.SUCCESS, _(msg_string))

    return redirect('event.edit', id=new_event.id)


@is_enabled('events')
@login_required
def add_from_template(request, id):
    if not has_perm(request.user, 'events.add_event'):
        raise Http403

    event = get_object_or_404(Event.objects.get_queryset_templates(), id=id)
    new_event = copy_event(event, request.user)
    new_event.status_detail = 'active'
    new_event.save()

    EventLog.objects.log(instance=new_event)
    msg_string = 'An new event has been sucessfully added from template: %s.<br />Edit the new event (set to <strong>private</strong>) below.' % str(event)
    messages.add_message(request, messages.SUCCESS, _(msg_string))

    return redirect('event.edit', id=new_event.id)


@is_enabled('events')
@login_required
def minimal_add(request, form_class=PendingEventForm, template_name="events/minimal_add.html"):
    """
    Minimal add for events. Events created here require admin approval.
    This does not require users to have the add_event permission.
    The minimaladdform setting must be enabled for this form to be active.
    """
    # check if this form is enabled for use.
    active = get_setting('module', 'events', 'minimaladdform')
    # raise 404 if form not active
    if not active:
        raise Http404

    form_place = PlaceForm(request.POST or None, prefix="place")
    form_organizer = OrganizerForm(request.POST or None, request.FILES or None, prefix='organizer')
    form_sponsor = SponsorForm(request.POST or None, request.FILES or None, prefix='sponsor')

    if request.method == "POST":
        form = form_class(request.POST, request.FILES, user=request.user,)

        if all([fm.is_valid() for fm in [form, form_place, form_organizer, form_sponsor]]):
            event = form.save(commit=False)

            # update all permissions and save the model
            event = update_perms_and_save(request, form, event)
            form.save_m2m()

            # handle image
            photo = form.cleaned_data['photo_upload']
            if photo:
                image = EventPhoto()
                image.object_id = event.id
                image.content_type = ContentType.objects.get_for_model(event.__class__)
                image.creator = request.user
                image.creator_username = request.user.username
                image.owner = request.user
                image.owner_username = request.user.username
                filename = "{}-{}".format(event.id, photo.name)
                photo.file.seek(0)
                image.file.save(filename, photo)
                event.image = image

            # save place
            place = form_place.save()
            event.place = place
            # save organizer
            organizer = form_organizer.save()
            logo = form_organizer.cleaned_data['image_upload']
            if logo:
                organizer.upload(logo, request.user, event)

            sponsor = form_sponsor.save()
            logo = form_sponsor.cleaned_data['image_upload']
            if logo:
                sponsor.upload(logo, request.user, event)

            organizer.event.set([event])
            organizer.save() # save again

            sponsor.event.set([event])
            sponsor.save()

            assign_files_perms(place)
            assign_files_perms(organizer)
            assign_files_perms(sponsor)

            # place event into pending queue
            event.status = True
            event.status_detail = 'pending'
            event.save(log=False)

            if request.user.is_superuser:
                msg_string = 'Successfully added %s.\n ' % str(event)
                msg_string += 'Note that this event is in pending. '
                msg_string += 'You can activate/edit if needed.'
            else:
                msg_string = 'Your event submission has been received. '
                msg_string += 'It is now subject to approval.'
            messages.add_message(request, messages.SUCCESS,
                _(msg_string))

            recipients = get_notice_recipients('site', 'global', 'allnoticerecipients')
            admin_emails = get_setting('module', 'events', 'admin_emails').replace(" ", "").split(",")

            recipients = recipients + admin_emails

            if recipients and notification:
                notification.send_emails(recipients, 'event_added', {
                    'event':event,
                    'user':request.user,
                    'registrants_paid':event.registrants(with_balance=False),
                    'registrants_pending':event.registrants(with_balance=True),
                    'SITE_GLOBAL_SITEDISPLAYNAME': get_setting('site', 'global', 'sitedisplayname'),
                    'SITE_GLOBAL_SITEURL': get_setting('site', 'global', 'siteurl'),
                })
            if request.user.is_superuser:
                return redirect(reverse('event', args=[event.pk]))
            return redirect('events')
    else:
        form = form_class(user=request.user,)

    return render_to_resp(request=request, template_name=template_name, context={
        'form': form,
        'form_place': form_place,
        'form_organizer': form_organizer,
        'form_sponsor': form_sponsor
        })


@is_enabled('events')
@login_required
def pending(request, template_name="events/pending.html"):
    """
    Show a list of pending events to be approved.
    """
    if not request.user.profile.is_superuser:
        raise Http403

    events = Event.objects.filter(status=True, status_detail='pending').order_by('start_dt')

    EventLog.objects.log()

    return render_to_resp(request=request, template_name=template_name, context={
        'events': events,
        })


@login_required
def approve(request, event_id, template_name="events/approve.html"):
    """
    Approve a selected event
    """

    if not request.user.profile.is_superuser:
        raise Http403

    event = get_object_or_404(Event, pk=event_id)

    if request.method == "POST":
        event.status = True
        event.status_detail = 'active'
        event.save()
        msg_string = 'Successfully approved %s' % str(event)
        messages.add_message(request, messages.SUCCESS, _(msg_string))

        return redirect('event', id=event_id)

    return render_to_resp(request=request, template_name=template_name, context={
        'event': event,
        })


@login_required
def list_addons(request, event_id, template_name="events/addons/list.html"):
    """List addons of an event"""

    event = get_object_or_404(Event.objects.get_all(), pk=event_id)

    if not has_view_perm(request.user,'events.view_event', event):
        raise Http404

    return render_to_resp(request=request, template_name=template_name, context={
        'event':event,
        'addons':event.addon_set.all().order_by('position'),
    })


@login_required
def add_addon(request, event_id, template_name="events/addons/add.html"):
    """Add an addon for an event"""
    event = get_object_or_404(Event.objects.get_all(), pk=event_id)

    if not has_perm(request.user,'events.change_event', event):
        raise Http404

    OptionFormSet = modelformset_factory(
        AddonOption,
        formset=AddonOptionBaseModelFormSet,
        form=AddonOptionForm,
        extra=1)

    if request.method == "POST":
        form = AddonForm(request.POST)
        formset = OptionFormSet(request.POST, queryset=AddonOption.objects.none(), prefix="options", auto_id='options_formset')
        if False not in (form.is_valid(), formset.is_valid()):
            addon = form.save(commit=False)
            addon.event = event
            addon.save()

            options = formset.save(commit=False)
            for option in options:
                option.addon = addon
                option.save()

            EventLog.objects.log(instance=addon)
            msg_string = 'Successfully added %s' % str(addon)
            messages.add_message(request, messages.SUCCESS, _(msg_string))
            return redirect('event', event.pk)
    else:
        form = AddonForm()
        formset = OptionFormSet(queryset=Addon.objects.none(), prefix="options", auto_id='options_formset')

    multi_event_forms = [formset]

    return render_to_resp(request=request, template_name=template_name, context={
        'form': form,
        'event':event,
        'formset': multi_event_forms,
    })


@login_required
def edit_addon(request, event_id, addon_id, template_name="events/addons/edit.html"):
    """Edit addon for an event"""
    event = get_object_or_404(Event.objects.get_all(), pk=event_id)

    if not has_perm(request.user,'events.change_event', event):
        raise Http404

    addon = get_object_or_404(Addon, event=event, pk=addon_id)

    options_set = AddonOption.objects.filter(addon=addon)
    extra_form = 0
    if not options_set.exists():
        extra_form = 1
    OptionFormSet = modelformset_factory(
        AddonOption,
        formset=AddonOptionBaseModelFormSet,
        form=AddonOptionForm,
        extra=extra_form,
        can_delete=True)

    if request.method == "POST":
        form = AddonForm(request.POST, instance=addon)
        formset = OptionFormSet(request.POST, queryset=options_set, prefix="options", auto_id='options_formset')
        if False not in (form.is_valid(), formset.is_valid()):
            addon = form.save()
            options = formset.save(commit=False)
            for option in options:
                option.addon = addon
                option.save()

            EventLog.objects.log(instance=addon)
            msg_string = 'Successfully updated %s' % str(addon)
            messages.add_message(request, messages.SUCCESS, _(msg_string))
            return redirect('event', event.pk)
    else:
        form = AddonForm(instance=addon)
        formset = OptionFormSet(queryset=options_set, prefix="options", auto_id='options_formset')

    multi_event_forms = [formset]

    return render_to_resp(request=request, template_name=template_name, context={
        'formset':multi_event_forms,
        'form':form,
        'event':event,
    })


@login_required
def disable_addon(request, event_id, addon_id):
    """disable addon for an event"""
    event = get_object_or_404(Event.objects.get_all(), pk=event_id)

    if not has_perm(request.user,'events.change_event', event):
        raise Http404

    addon = get_object_or_404(Addon, pk=addon_id)
    EventLog.objects.log(instance=addon)
    addon.delete() # this just renders it inactive to not cause deletion of already existing regaddons
    msg_string = "Successfully disabled the %s" % addon.title
    messages.add_message(request, messages.SUCCESS, _(msg_string))

    return redirect('event.list_addons', event.id)


@login_required
def enable_addon(request, event_id, addon_id):
    """enable addon for an event"""
    event = get_object_or_404(Event.objects.get_all(), pk=event_id)

    if not has_perm(request.user,'events.change_event', event):
        raise Http404

    addon = get_object_or_404(Addon, pk=addon_id)
    addon.status = True
    addon.save()

    EventLog.objects.log(instance=addon)
    msg_string = "Successfully enabled the %s" % addon.title
    messages.add_message(request, messages.SUCCESS, _(msg_string))

    return redirect('event.list_addons', event.id)


@login_required
def delete_addon(request, event_id, addon_id):
    """delete an addon for an event"""
    event = get_object_or_404(Event.objects.get_all(), pk=event_id)

    if not has_perm(request.user,'events.change_event', event):
        raise Http404

    addon = get_object_or_404(Addon, pk=addon_id)
    EventLog.objects.log(instance=addon)
    addon.delete(from_db=True) # this just renders it inactive to not cause deletion of already existing regaddons
    msg_string = "Successfully deleted the %s" % addon.title
    messages.add_message(request, messages.SUCCESS, _(msg_string))

    return redirect('event.list_addons', event.id)


@login_required
def create_ics(request, template_name="events/ics.html"):
    """Create ICS"""

    if not request.user.is_superuser:
        raise Http403

    if request.method == 'POST':
        form = EventICSForm(request.POST)
        if form.is_valid():
            ics_id = run_precreate_ics('events', 'event', form.cleaned_data['user'])
            return redirect('ics.status', ics_id)
    else:
        form = EventICSForm()

    return render_to_resp(request=request, template_name=template_name, context={
        'form': form,
    })


@is_enabled('events')
@login_required
def myevents(request, template_name='events/myevents.html'):
    """ Logged-in user's registered events"""
    events = Event.objects.filter(registration__registrant__email=request.user.email,
                                  registration__registrant__cancel_dt=None).distinct()
    show = request.GET.get('show', 'all')
    if show == 'upcoming':
        events = events.exclude(end_dt__lt=timezone.now())
    elif show == 'past':
        events = events.filter(end_dt__lt=timezone.now())

    events = events.order_by('-start_dt')

    EventLog.objects.log()

    return render_to_resp(
        request=request, template_name=template_name,
        context={'events': events, 'show': show})


@login_required
def download_template_csv(request, file_ext='.csv'):
    if not request.user.profile.is_superuser:
        raise Http403

    if file_ext == '.csv':
        filename = "import-events.csv"
    else:
        filename = "import-events.xls"
    import_field_list = [
        "type",
        "title",
        "description",
        "all_day",
        "start_dt",
        "end_dt",
        "timezone",
        "place__name",
        "place__description",
        "place__address",
        "place__city",
        "place__state",
        "place__zip",
        "place__country",
        "place__url",
        "on_weekend",
        "external_url",
    ]
    data_row_list = []

    return render_excel(filename, import_field_list, data_row_list, file_ext)


@login_required
def import_add(request, form_class=ImportForm,
                    template_name="events/imports/events_add.html"):
    """Event Import Step 1: Validates and saves import file"""
    if not request.user.profile.is_superuser:
        raise Http403

    if request.method == 'POST':
        form = form_class(request.POST, request.FILES)
        if form.is_valid():
            import_i = form.save(commit=False)
            import_i.app_label = 'events'
            import_i.model_name = 'event'
            import_i.save()

            EventLog.objects.log()

            # reset the password_promt session
            if 'password_promt' in request.session:
                del request.session['password_promt']

            return HttpResponseRedirect(
                reverse('event.import_preview', args=[import_i.id]))
    else:
        form = form_class()
    return render_to_resp(request=request, template_name=template_name,
        context={'form': form})


@login_required
def import_preview(request, import_id,
                    template_name="events/imports/events_preview.html"):
    """Import Step 2: Preview import result"""

    if not request.user.profile.is_superuser:
        raise Http403

    import_i = get_object_or_404(Import, id=import_id)

    event_list, invalid_list = event_import_process(import_i,
                                                        preview=True)

    return render_to_resp(request=request, template_name=template_name, context={
        'total': import_i.total_created + import_i.total_invalid,
        'event_list': event_list,
        'import_i': import_i,
    })


@login_required
def import_process(request, import_id,
                template_name="events/imports/events_process.html"):
    """Import Step 3: Import into database"""

    if not request.user.profile.is_superuser:
        raise Http403   # admin only page

    import_i = get_object_or_404(Import, id=import_id)

    subprocess.Popen([python_executable(), 'manage.py', 'import_events', str(import_id)])

    return render_to_resp(request=request, template_name=template_name, context={
        'total': import_i.total_created + import_i.total_invalid,
        "import_i": import_i,
    })


@is_enabled('events')
@login_required
@password_required
def export(request, template_name="events/export.html"):
    """Export Directories"""
    if not request.user.profile.is_superuser:
        raise Http403

    form = EventExportForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        start_dt = form.cleaned_data['start_dt']
        end_dt = form.cleaned_data['end_dt']
        by_type = form.cleaned_data['by_type']
        identifier = int(time.time())
        temp_file_path = 'export/events/%s_temp.csv' % identifier
        default_storage.save(temp_file_path, ContentFile(b''))

        process_options = [python_executable(), "manage.py", "event_export_process",
                           "--identifier=%s" % identifier,
                           "--user=%s" % request.user.id]
        if by_type:
            process_options.append("--type=%s" % by_type.pk)
        if start_dt:
            process_options.append(f'--start_dt={date_format(start_dt, "SHORT_DATE_FORMAT")}')
        if end_dt:
            process_options.append(f'--end_dt={date_format(end_dt, "SHORT_DATE_FORMAT")}')

        # start the process
        subprocess.Popen(process_options)
        EventLog.objects.log()
        return HttpResponseRedirect(reverse('event.export_status', args=[identifier]))

    context = {'form': form}
    return render_to_resp(request=request, template_name=template_name, context=context)


@is_enabled('events')
@login_required
@password_required
def export_status(request, identifier, template_name="events/export_status.html"):
    """Display export status"""
    if not request.user.profile.is_superuser:
        raise Http403

    export_path = 'export/events/%s.csv' % identifier
    download_ready = False
    if default_storage.exists(export_path):
        download_ready = True
    else:
        temp_export_path = 'export/events/%s_temp.csv' % identifier
        if not default_storage.exists(temp_export_path) and \
                not default_storage.exists(export_path):
            raise Http404

    context = {'identifier': identifier,
               'download_ready': download_ready}
    return render_to_resp(request=request, template_name=template_name, context=context)


@is_enabled('events')
@login_required
@password_required
def export_download(request, identifier):
    """Download the directories export."""
    if not request.user.profile.is_superuser:
        raise Http403

    file_name = '%s.csv' % identifier
    file_path = 'export/events/%s' % file_name
    if not default_storage.exists(file_path):
        raise Http404

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="events_export_%s"' % file_name
    response.content = default_storage.open(file_path).read()
    return response


@login_required
def reports_financial(request, template_name="events/financial_reports.html"):
    if not request.user.profile.is_superuser:
        raise Http403

    events = Event.objects.all().order_by('start_dt')
    form = EventReportFilterForm(request.GET or None)
    sort_by = 'start_dt'
    sort_direction = ''
    event_type = None
    if form.is_valid():
        event_type = form.cleaned_data['event_type']
        if 'export' in request.GET:
            identifier = int(time.time())
            start_dt = form.cleaned_data['start_dt']
            end_dt = form.cleaned_data['end_dt']
            sort_by = form.cleaned_data['sort_by']
            sort_direction = form.cleaned_data['sort_direction']
            temp_file_path = 'export/events/%s_temp.csv' % identifier
            default_storage.save(temp_file_path, ContentFile(b''))
            # start the process
            subprocess.Popen([python_executable(), "manage.py",
                              "events_financial_export_process",
                              '--identifier=%s' % identifier,
                              '--start_dt={}'.format(start_dt),
                              '--end_dt={}'.format(end_dt),
                              '--event_type={}'.format(event_type),
                              '--sort_by={}'.format(sort_by),
                              '--sort_direction={}'.format(sort_direction),
                              '--user=%s' % request.user.id])
            # log an event
            EventLog.objects.log()
            return HttpResponseRedirect(reverse('event.reports.financial.export_status', args=[identifier]))

        events = form.filter(queryset=events)
        sort_by = form.cleaned_data.get('sort_by') or 'start_dt'
        sort_direction = form.cleaned_data.get('sort_direction')
    else:
        if settings.USE_TZ:
            events = events.filter(Q(start_dt__gte=timezone.make_aware(form.initial_start_dt)) & Q(start_dt__lte=timezone.make_aware(form.initial_end_dt)))
        else:
            events = events.filter(Q(start_dt__gte=form.initial_start_dt) & Q(start_dt__lte=form.initial_end_dt))


    if event_type:
        events = events.filter(type_id=event_type)
    events = events.order_by('{}{}'.format(sort_direction, sort_by))

    context = {'events' : events,
                'form' : form}

    return render_to_resp(request=request, template_name=template_name, context=context)


@login_required
def financial_export_status(request, identifier, template_name="events/financial_export_status.html"):
    if not request.user.profile.is_superuser:
        raise Http403

    export_path = 'export/events/%s.csv' % identifier
    download_ready = False
    if default_storage.exists(export_path):
        download_ready = True
    else:
        temp_export_path = 'export/events/%s_temp.csv' % identifier
        if not default_storage.exists(temp_export_path) and \
                not default_storage.exists(export_path):
            raise Http404

    context = {'identifier': identifier,
               'download_ready': download_ready}
    return render_to_resp(request=request, template_name=template_name, context=context)



@login_required
def financial_export_download(request, identifier):
    if not request.user.profile.is_superuser:
        raise Http403

    file_name = '%s.csv' % identifier
    file_path = 'export/events/%s' % file_name
    if not default_storage.exists(file_path):
        raise Http404

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="events_financial_export_%s"' % file_name
    response.content = default_storage.open(file_path).read()
    return response

