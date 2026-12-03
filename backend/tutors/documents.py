"""MongoEngine documents for tutor profiles, catalogues and recruitment."""

from datetime import datetime, timezone

from bson.int64 import Int64
from mongoengine import (
    BooleanField, CASCADE, DateTimeField, DecimalField, Document, EmailField, IntField, LongField,
    ReferenceField, SequenceField, StringField, URLField,
)

from accounts.passwords import (
    check_bcrypt_password, check_previous_password_format, is_bcrypt_password,
    make_bcrypt_password,
)


class BigIntDocument(Document):
    """MongoDB document with a collection-local signed 64-bit primary key."""

    meta = {'abstract': True}
    id = SequenceField(primary_key=True, value_decorator=Int64)


class TimestampedDocument(BigIntDocument):
    meta = {'abstract': True}

    created_at = DateTimeField(default=lambda: datetime.now(timezone.utc))
    updated_at = DateTimeField(default=lambda: datetime.now(timezone.utc))

    def save(self, *args, **kwargs):
        self.updated_at = datetime.now(timezone.utc)
        return super().save(*args, **kwargs)


class Subject(BigIntDocument):
    slug = StringField(required=True, unique=True, max_length=180)
    name = StringField(required=True, max_length=150)
    category = StringField(max_length=150, null=True)
    level = StringField(max_length=250, null=True)
    # 1 = active, 0 = inactive. Existing records without this field stay active.
    status = IntField(required=True, choices=(0, 1), default=1)
    meta = {'collection': 'subjects', 'indexes': ['category', 'name', 'status']}


class Province(BigIntDocument):
    slug = StringField(required=True, unique=True, max_length=180)
    name = StringField(required=True, max_length=150)
    code = StringField(max_length=10, null=True)
    meta = {'collection': 'provinces', 'indexes': ['code', 'name']}


class District(BigIntDocument):
    """Legacy cấp huyện collection, kept only to read existing records."""
    slug = StringField(required=True, unique=True, max_length=180)
    province = ReferenceField(Province, required=True, db_field='province_id')
    name = StringField(required=True, max_length=150)
    meta = {'collection': 'districts', 'indexes': ['province', 'name']}


class Ward(BigIntDocument):
    """Đơn vị hành chính cấp xã after the 2025 two-tier reform."""

    TYPE_WARD = 'ward'
    TYPE_COMMUNE = 'commune'
    TYPE_SPECIAL_ZONE = 'special_zone'
    TYPE_CHOICES = (TYPE_WARD, TYPE_COMMUNE, TYPE_SPECIAL_ZONE)

    slug = StringField(required=True, unique=True, max_length=180)
    code = StringField(required=True, unique=True, max_length=10)
    province = ReferenceField(Province, required=True, db_field='province_id')
    name = StringField(required=True, max_length=150)
    type = StringField(required=True, choices=TYPE_CHOICES, default=TYPE_COMMUNE)
    meta = {
        'collection': 'wards',
        'indexes': ['province', 'type', {'fields': ['province', 'name'], 'unique': True}],
    }


class Tutor(TimestampedDocument):
    """A tutor account created by an administrator or an approved recruitment flow."""

    STATUS_ACTIVE = 'active'
    STATUS_INACTIVE = 'inactive'
    # A limited account issued to a recruitment candidate for the trial round.
    # It can sign in until ``trial_expires_at`` but is never public and cannot
    # take classes; every public query filters on STATUS_ACTIVE so it is hidden.
    STATUS_TRIAL = 'trial'
    STATUS_CHOICES = (STATUS_ACTIVE, STATUS_INACTIVE, STATUS_TRIAL)

    slug = StringField(required=True, unique=True, max_length=180)
    name = StringField(required=True, max_length=150)
    email = EmailField(required=True, unique=True, max_length=254)
    # Nullable only for legacy applicant records; admin-created tutors must pass
    # the create-form validation, which always supplies a password.
    password_hash = StringField(null=True, db_field='password')
    phone = StringField(max_length=20, null=True)
    avatar = StringField(max_length=1000, null=True)
    avatar_public_id = StringField(max_length=1000, null=True)
    # Public professional profile. These values are supplied and maintained
    # by the tutor instead of being hard-coded in the web UI.
    birth_year = IntField(null=True, min_value=1900, max_value=2100)
    gender = StringField(choices=('male', 'female', 'other'), null=True)
    hometown = StringField(max_length=250, null=True)
    voice = StringField(max_length=150, null=True)
    headline = StringField(max_length=250, null=True)
    bio = StringField(null=True)
    education_level = StringField(max_length=150, null=True)
    major = StringField(max_length=250, null=True)
    institution = StringField(max_length=350, null=True)
    experience_years = IntField(default=0, min_value=0)
    hourly_rate_min = IntField(null=True, min_value=0)
    hourly_rate_max = IntField(null=True, min_value=0)
    teaching_mode = StringField(required=True, choices=('online', 'offline', 'both'))
    video_url = URLField(max_length=1000, null=True)
    is_verified = BooleanField(default=False)
    status = StringField(required=True, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    trial_expires_at = DateTimeField(null=True)
    rating_avg = DecimalField(precision=2, default=0, min_value=0, max_value=5)
    rating_count = IntField(default=0, min_value=0)
    oauth_provider = StringField(choices=('local', 'google', 'facebook', 'clerk'), null=True)
    oauth_uid = StringField(max_length=255, null=True)
    # Admin-issued credentials require a password change after the first login.
    # The temporary password remains valid until the tutor explicitly changes it.
    must_change_password = BooleanField(default=True)
    # Incrementing this value revokes all previously issued tutor JWTs.
    token_version = IntField(default=1, min_value=1)
    password_reset_after = DateTimeField(null=True)
    meta = {'collection': 'tutors', 'indexes': [
        # Only OAuth identities participate in this unique index. Admin-issued
        # tutors use password login and keep both fields null, so they must not
        # collide with each other.
        {
            'fields': ['oauth_provider', 'oauth_uid'],
            'unique': True,
            'name': 'unique_tutor_oauth_identity_v2',
            'partialFilterExpression': {'oauth_uid': {'$type': 'string'}},
        },
        'status', 'teaching_mode', 'is_verified', '-rating_avg',
        # The public directory always filters active tutors then sorts by
        # verification, rating and name. A compound index prevents MongoDB
        # from scanning and sorting the whole tutor collection on a cold
        # request before the short public-response cache is populated.
        {
            'fields': ['status', '-is_verified', '-rating_avg', 'name'],
            'name': 'public_tutor_directory_v1',
        },
    ]}

    def set_password(self, raw_password):
        self.password_hash = make_bcrypt_password(raw_password)

    @property
    def is_trial(self):
        return self.status == self.STATUS_TRIAL

    def trial_has_expired(self, now=None):
        if not self.is_trial or self.trial_expires_at is None:
            return False
        expires_at = self.trial_expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        return expires_at <= (now or datetime.now(timezone.utc))

    def can_sign_in(self, now=None):
        """Active tutors, and trial tutors whose trial window is still open."""
        if self.status == self.STATUS_ACTIVE:
            return True
        return self.is_trial and not self.trial_has_expired(now)

    def check_password(self, raw_password):
        if is_bcrypt_password(self.password_hash):
            return check_bcrypt_password(raw_password, self.password_hash)
        if check_previous_password_format(raw_password, self.password_hash):
            self.set_password(raw_password)
            self.save()
            return True
        return False

    def clean(self):
        if (
            self.hourly_rate_min is not None
            and self.hourly_rate_max is not None
            and self.hourly_rate_min > self.hourly_rate_max
        ):
            raise ValueError('hourly_rate_min must not exceed hourly_rate_max.')


class TutorPasswordResetToken(BigIntDocument):
    """One-time password-reset link for a Tutor account.

    Mirrors ``accounts.documents.UserPasswordResetToken`` so the public
    forgot-password flow can serve both account types through one endpoint.
    Only a keyed digest is persisted; the raw token exists solely in the email.
    """

    tutor = ReferenceField(Tutor, required=True, reverse_delete_rule=CASCADE, db_field='tutor_id')
    token_digest = StringField(required=True, unique=True, max_length=64)
    token_version = IntField(default=1, min_value=1)
    is_used = BooleanField(default=False)
    expires_at = DateTimeField(required=True)
    used_at = DateTimeField(null=True)
    created_at = DateTimeField(default=lambda: datetime.now(timezone.utc))

    meta = {
        'collection': 'tutor_password_reset_tokens',
        'indexes': [
            'tutor', 'token_digest', '-created_at', ('tutor', '-created_at'),
            # Keep expired records for one extra hour so the per-account email
            # limit remains effective; API validation still expires links at 5m.
            {'fields': ['expires_at'], 'expireAfterSeconds': 3600},
        ],
    }


class TutorSubject(BigIntDocument):
    tutor = ReferenceField(Tutor, required=True, db_field='tutor_id')
    subject = ReferenceField(Subject, required=True, db_field='subject_id')
    level = StringField(max_length=150, null=True)
    price_per_hour = IntField(null=True, min_value=0)
    meta = {
        'collection': 'tutor_subjects',
        'indexes': [
            {'fields': ['tutor', 'subject', 'level'], 'unique': True},
            # Public filters start from a subject and then resolve tutors.
            'subject',
        ],
    }


class TutorSubjectChangeRequest(TimestampedDocument):
    """A tutor's subject add/remove request, approved by an administrator."""

    ACTION_ADD = 'add'
    ACTION_REMOVE = 'remove'
    ACTION_UPDATE_PRICE = 'update_price'
    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'

    tutor = ReferenceField(Tutor, required=True, reverse_delete_rule=CASCADE, db_field='tutor_id')
    subject = ReferenceField(Subject, required=True, db_field='subject_id')
    action = StringField(required=True, choices=(ACTION_ADD, ACTION_REMOVE, ACTION_UPDATE_PRICE))
    level = StringField(max_length=150, null=True)
    price_per_hour = IntField(null=True, min_value=0)
    note = StringField(max_length=1000, null=True)
    status = StringField(
        required=True,
        choices=(STATUS_PENDING, STATUS_APPROVED, STATUS_REJECTED),
        default=STATUS_PENDING,
    )
    reviewed_by = ReferenceField('Admin', null=True, db_field='reviewed_by')
    reviewed_at = DateTimeField(null=True)
    review_note = StringField(max_length=1000, null=True)
    meta = {
        'collection': 'tutor_subject_change_requests',
        'indexes': ['tutor', 'subject', 'status', '-created_at'],
    }


class TutorTeachingArea(BigIntDocument):
    tutor = ReferenceField(Tutor, required=True, db_field='tutor_id')
    province = ReferenceField(Province, required=True, db_field='province_id')
    district = ReferenceField(District, null=True, db_field='district_id')
    ward = ReferenceField(Ward, null=True, db_field='ward_id')
    meta = {'collection': 'tutor_teaching_areas', 'indexes': ['tutor', 'province', 'district', 'ward']}


class TutorAvailability(BigIntDocument):
    """A recurring weekly time window explicitly published by a tutor."""

    tutor = ReferenceField(Tutor, required=True, db_field='tutor_id')
    weekday = IntField(required=True, min_value=0, max_value=6)
    period = StringField(required=True, choices=('morning', 'afternoon', 'evening'))
    is_available = BooleanField(default=True)
    meta = {
        'collection': 'tutor_availability',
        'indexes': [
            {'fields': ['tutor', 'weekday', 'period'], 'unique': True},
            'tutor', 'weekday', 'is_available',
        ],
    }


class TutorApplication(TimestampedDocument):
    WORKFLOW_APPLICATION = 'application'
    WORKFLOW_REVIEW = 'review'
    WORKFLOW_INTERVIEW = 'interview'
    WORKFLOW_TRIAL = 'trial'
    WORKFLOW_ONBOARDING = 'onboarding'
    WORKFLOW_COMPLETED = 'completed'
    WORKFLOW_CHOICES = (
        WORKFLOW_APPLICATION, WORKFLOW_REVIEW, WORKFLOW_INTERVIEW,
        WORKFLOW_TRIAL, WORKFLOW_ONBOARDING, WORKFLOW_COMPLETED,
    )

    name = StringField(required=True, max_length=150)
    email = EmailField(required=True, max_length=254)
    phone = StringField(required=True, max_length=20)
    # Optional link to the admin recruitment notice the tutor applied for.
    # Generic tutor registrations can leave this empty.
    job_posting = ReferenceField('JobPosting', null=True, db_field='job_posting_id')
    cv_file = StringField(max_length=1000, null=True)
    id_card_file = StringField(max_length=1000, null=True)
    education_proof_file = StringField(max_length=1000, null=True)
    cover_letter = StringField(null=True)
    status = StringField(required=True, choices=('pending', 'reviewing', 'approved', 'rejected'), default='pending')
    # Recruitment has several operational steps while the public status keeps
    # the original API contract.  These fields are additive and therefore safe
    # for existing MongoDB documents that predate the workflow.
    workflow_stage = StringField(choices=WORKFLOW_CHOICES, default=WORKFLOW_APPLICATION)
    rejected_reason = StringField(null=True)
    decision_note = StringField(null=True, max_length=2000)
    reviewed_by = ReferenceField('Admin', null=True, db_field='reviewed_by')
    reviewed_at = DateTimeField(null=True)
    interview_at = DateTimeField(null=True)
    interview_mode = StringField(choices=('online', 'offline'), null=True)
    interview_location = StringField(null=True, max_length=500)
    interview_note = StringField(null=True, max_length=2000)
    trial_at = DateTimeField(null=True)
    # Trial scheduling has its own delivery details so the interview invite
    # remains visible after an applicant advances to the next stage.
    trial_mode = StringField(choices=('online', 'offline'), null=True)
    trial_location = StringField(null=True, max_length=500)
    trial_note = StringField(null=True, max_length=2000)
    onboarding_status = StringField(
        choices=('pending', 'processing', 'completed'),
        default='pending',
    )
    onboarded_tutor = ReferenceField('Tutor', null=True, db_field='onboarded_tutor_id')
    # Limited login issued for the trial round; replaced by the real account
    # at onboarding, discarded when the candidate fails or the record is deleted.
    trial_tutor = ReferenceField('Tutor', null=True, db_field='trial_tutor_id')
    # What the candidate teaches in the trial round: shown read-only in their
    # limited portal. The attendees are free text, never real student accounts.
    trial_subject = ReferenceField('Subject', null=True, db_field='trial_subject_id')
    trial_level = StringField(max_length=150, null=True)
    trial_topic = StringField(max_length=2000, null=True)
    trial_attendees = StringField(max_length=500, null=True)
    feedback_sent_at = DateTimeField(null=True)
    last_feedback_type = StringField(null=True, max_length=50)
    meta = {
        'collection': 'tutor_applications',
        'indexes': [
            'status', 'workflow_stage', 'email', 'job_posting', 'reviewed_by',
            'onboarding_status', '-created_at',
            # Public boards exclude postings whose tutor application was
            # approved; this avoids scanning every approved application.
            {'fields': ['status', 'job_posting'], 'name': 'approved_job_posting_v1'},
        ],
    }


class JobPosting(TimestampedDocument):
    slug = StringField(required=True, unique=True, max_length=180)
    posted_by_type = StringField(required=True, choices=('admin', 'parent', 'student'))
    posted_by_id = LongField(required=True, min_value=1)
    subject = ReferenceField(Subject, required=True, db_field='subject_id')
    province = ReferenceField(Province, null=True, db_field='province_id')
    district = ReferenceField(District, null=True, db_field='district_id')
    ward = ReferenceField(Ward, null=True, db_field='ward_id')
    grade = StringField(max_length=100, null=True)
    title = StringField(required=True, max_length=250)
    description = StringField(required=True)
    budget_min = IntField(null=True, min_value=0)
    budget_max = IntField(null=True, min_value=0)
    schedule_expect = StringField(null=True)
    # A class request can be taught online, in person, or flexibly by either.
    # ``both`` preserves the intended behaviour for requests created before
    # this field was introduced.
    teaching_mode = StringField(
        required=True,
        choices=('online', 'offline', 'both'),
        default='both',
    )
    status = StringField(required=True, choices=('open', 'closed'), default='open')
    meta = {'collection': 'job_postings', 'indexes': [
        'status', 'posted_by_type', 'subject', 'province', 'district', 'ward', '-created_at',
        # Public class/recruitment boards filter open postings by subject and
        # then sort newest first. Keep that common paginated query covered as
        # the number of postings grows.
        {'fields': ['status', 'subject', '-created_at'], 'name': 'public_open_jobs_v1'},
        # The learner portal filters their own postings then displays newest
        # first. Keep that request on one index instead of a collection scan.
        {'fields': ['posted_by_type', 'posted_by_id', '-created_at'], 'name': 'owner_class_postings_v1'},
    ]}

    def clean(self):
        if (
            self.budget_min is not None
            and self.budget_max is not None
            and self.budget_min > self.budget_max
        ):
            raise ValueError('budget_min must not exceed budget_max.')


class JobApplication(TimestampedDocument):
    job_posting = ReferenceField(JobPosting, required=True, db_field='job_posting_id')
    tutor = ReferenceField(Tutor, required=True, db_field='tutor_id')
    cover_letter = StringField(null=True)
    status = StringField(required=True, choices=('pending', 'accepted', 'rejected'), default='pending')
    meta = {
        'collection': 'job_applications',
        'indexes': [
            {'fields': ['job_posting', 'tutor'], 'unique': True},
            'status',
            # Used by public job counters and the filled-posting exclusion.
            {'fields': ['status', 'job_posting']},
            # Used when a learner opens applications for one posted class.
            {'fields': ['job_posting', '-created_at'], 'name': 'class_applications_feed_v1'},
        ],
    }
