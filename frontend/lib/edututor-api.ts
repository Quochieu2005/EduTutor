/**
 * Client duy nhất cho toàn bộ API công khai trong Swagger EduTutor.
 *
 * Không hard-code host: Axios `api` lấy NEXT_PUBLIC_API_URL, nên local dùng
 * Django localhost còn Vercel dùng Render chỉ bằng biến môi trường.
 */
import {
  api,
  dedupedApiGet,
  registerApiMutationHandler,
  type EduTutorRequestConfig,
} from "./api";

export type Page<T> = { count: number; next: string | null; previous: string | null; results: T[] };
export type Banner = { id: number; slug: string | null; title: string | null; image: string; link_url: string | null; sort_order: number };
export type BlogCategory = { slug: string; name: string };
export type BlogPost = { slug: string; title: string; excerpt: string | null; thumbnail: string | null; published_at: string | null; category: BlogCategory | null };
export type BlogPostDetail = BlogPost & { content: string };
export type TutorReview = {
  id: number;
  lesson_id: number;
  student: string;
  tutor: string;
  rating: number;
  comment: string | null;
  admin_reply: string | null;
  created_at: string | null;
};
export type TutorQuestion = {
  id: number;
  tutor: string;
  student: string;
  content: string;
  answer: string | null;
  created_at: string | null;
  answered_at: string | null;
};
export type Subject = {
  id: number;
  slug: string;
  name: string;
  description?: string | null;
  category?: string | { slug: string; name: string } | null;
  level?: string | null;
  tutor_count?: number;
};
export type Province = { id: number; slug: string; name: string; code?: string | null };
export type Ward = { id: number; slug: string; name: string; code?: string | null; type: string };
export type TutorAvailability = { tutor: { id: number; slug: string; name: string }; slots: Array<{ weekday: number; period: "morning" | "afternoon" | "evening" }> };
export type TutorTrialSession = {
  scheduled_at: string | null;
  mode: "online" | "offline" | null;
  location: string | null;
  note: string | null;
  subject: string | null;
  level: string | null;
  topic: string | null;
  attendees: string | null;
  expires_at: string | null;
};

export type TutorSubjectChangeRequest = {
  id: number;
  subject: { id: number; slug: string; name: string };
  action: "add" | "remove" | "update_price";
  level: string | null;
  price_per_hour: number | null;
  note: string | null;
  status: "pending" | "approved" | "rejected";
  review_note: string | null;
  created_at: string;
};
export type PublicTutor = { id: number; slug: string; name: string; avatar: string | null; birth_year: number | null; gender: "male" | "female" | "other" | null; hometown: string | null; voice: string | null; headline: string | null; bio: string | null; education_level: string | null; major: string | null; institution: string | null; experience_years: number; hourly_rate_min: number | null; hourly_rate_max: number | null; teaching_mode: "online" | "offline" | "both"; rating_avg: number; rating_count: number; subjects: Array<{ slug: string; name: string; level?: string | null; price_per_hour?: number | null }>; teaching_areas: Array<{ province_slug: string; province_name: string; ward_slug?: string | null; ward_name?: string | null }> };
export type TutorJob = { slug: string; posted_by_type: "admin" | "parent" | "student"; title: string; subject: { id: number; slug: string; name: string }; province: { id: number; slug: string; name: string } | null; district: { id: number; slug: string; name: string } | null; ward: { id: number; slug: string; name: string; type: string } | null; grade: string | null; description: string; budget_min: number | null; budget_max: number | null; schedule_expect: string | null; teaching_mode: "online" | "offline" | "both"; status: string; created_at: string; updated_at: string; applications_count: number };
export type TutorJobApplication = { id: number; job_slug: string; status: "pending" | "accepted" | "rejected"; cover_letter: string | null; created_at: string };
export type PostedClassApplication = { id: number; status: "pending" | "accepted" | "rejected"; cover_letter: string | null; created_at: string; tutor: { id: number; slug: string; name: string; email: string; phone: string | null; avatar: string | null; headline: string | null; experience_years: number; rating_avg: number; rating_count: number } };
export type PostedClassWithApplications = { slug: string; title: string; subject: string; status: "open" | "closed"; created_at: string; learning_request_id: number | null; applications: PostedClassApplication[] };
export type ActorNotification = {
  id: number; title: string; message: string; audience: string;
  delivered_at: string | null; sent_at: string | null; read_at: string | null;
  is_read: boolean;
};
export type LessonSession = {
  id: string; requestId: string; subject: string; studentName: string; studentPhone: string;
  tutorName: string; sessionDate: string; startTime: string; endTime: string;
  mode: "online" | "offline"; location: string; meetingUrl: string;
  status: "scheduled" | "completed" | "cancelled" | "no_show"; seriesId: string;
  attendanceAvailable?: boolean;
};

export type Payment = {
  id: number; code: string; billing_month: string | null; student: string; tutor: string;
  lesson_count: number; total_amount: number; status: "pending" | "paid" | "failed" | "refunded"; paid_at: string | null;
};
export type PaymentTransaction = { id: number; method: "cash" | "bank_transfer" | "momo" | "zalopay" | "vnpay"; amount: number; status: string; payment_reference: string | null };
export type PaymentDetail = Payment & {
  items: Array<{ lesson_id: number; session_date: string; subject: string; amount: number }>;
  transactions: PaymentTransaction[];
};
export type TutorEarnings = {
  billing_month: string; class_count: number; student_count: number; completed_lesson_count: number; agreed_tuition: number;
  commission_amount: number; payable_salary: number; paid_salary: number; pending_salary: number;
};
export type TutorPayout = {
  payment_id: number; code: string; billing_month: string | null; student: string; lesson_count: number; agreed_tuition: number;
  commission_amount: number; payout_amount: number; tuition_status: string; payout_status: "pending" | "paid"; paid_at: string | null;
};
export type Complaint = {
  id: number; target_type: "lesson" | "tutor" | "student" | "payment" | "other"; target_label: string; content: string;
  status: "new" | "processing" | "resolved" | "rejected"; response_message: string | null; created_at: string;
};
export type ComplaintPayload = Pick<Complaint, "target_type" | "target_label" | "content">;

function page<T>(data: T[] | Page<T>): Page<T> {
  return Array.isArray(data) ? { count: data.length, next: null, previous: null, results: data } : data;
}

type CacheEntry = { expiresAt: number; value: unknown };
const publicGetCache = new Map<string, CacheEntry>();
const inFlightGets = new Map<string, Promise<unknown>>();
const PUBLIC_CACHE_PREFIX = "edututor:public-api:v1:";

function readSessionCache(key: string): CacheEntry | undefined {
  if (typeof window === "undefined") return undefined;
  try {
    const raw = window.sessionStorage.getItem(`${PUBLIC_CACHE_PREFIX}${key}`);
    if (!raw) return undefined;
    const entry = JSON.parse(raw) as CacheEntry;
    return entry;
  } catch {
    return undefined;
  }
}

function writeSessionCache(key: string, entry: CacheEntry) {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.setItem(`${PUBLIC_CACHE_PREFIX}${key}`, JSON.stringify(entry));
  } catch {
    // Storage can be unavailable in private mode. The in-memory cache remains.
  }
}

function refreshPublicGet<T>(
  key: string,
  path: string,
  params: Record<string, unknown> | undefined,
  ttlMs: number,
): Promise<T> {
  const pending = inFlightGets.get(key);
  if (pending) return pending as Promise<T>;
  // Public reads do not need the current account token.  Keeping the request
  // anonymous avoids an Authorization/CORS preflight for every filter call on
  // the public boards, especially when a tutor/admin is already signed in.
  const request = api.get<T>(path, {
    params,
    _edututorSkipAuth: true,
  } as EduTutorRequestConfig).then(({ data }) => {
    const entry = { expiresAt: Date.now() + ttlMs, value: data };
    publicGetCache.set(key, entry);
    writeSessionCache(key, entry);
    return data;
  }).finally(() => {
    inFlightGets.delete(key);
  });
  inFlightGets.set(key, request);
  return request;
}

function invalidatePublicCache(pathPrefix: string) {
  for (const key of publicGetCache.keys()) {
    if (key.startsWith(pathPrefix)) publicGetCache.delete(key);
  }
  if (typeof window !== "undefined") {
    try {
      for (let index = window.sessionStorage.length - 1; index >= 0; index -= 1) {
        const storageKey = window.sessionStorage.key(index);
        if (storageKey?.startsWith(`${PUBLIC_CACHE_PREFIX}${pathPrefix}`)) {
          window.sessionStorage.removeItem(storageKey);
        }
      }
    } catch {
      // Storage can be unavailable; the in-memory cache was still cleared.
    }
  }
}

export function invalidatePublicApiCache() {
  invalidatePublicCache("");
}

// Writes can affect cards, counters, details, and filter options elsewhere.
// Clear this small cache after every successful mutation to keep views live.
registerApiMutationHandler(invalidatePublicApiCache);

function getKey(path: string, params?: Record<string, unknown>) {
  const normalized = params
    ? Object.entries(params)
        .filter(([, value]) => value !== undefined && value !== null && value !== "")
        // DRF treats an omitted page and `page=1` identically. Canonicalizing
        // that harmless difference lets the home page share one in-flight
        // request when two sections ask for the first page at once.
        .filter(([key, value]) => !(key === "page" && String(value) === "1"))
        .sort(([left], [right]) => left.localeCompare(right))
    : [];
  return `${path}?${JSON.stringify(normalized)}`;
}

async function cachedGet<T>(
  path: string,
  params?: Record<string, unknown>,
  ttlMs = 30_000,
): Promise<T> {
  const key = getKey(path, params);
  const now = Date.now();
  const cached = publicGetCache.get(key);
  if (cached && cached.expiresAt > now) return cached.value as T;
  const stored = readSessionCache(key);
  if (stored?.expiresAt && stored.expiresAt > now) {
    publicGetCache.set(key, stored);
    return stored.value as T;
  }
  // Never return an expired snapshot while refreshing only storage in the
  // background. That left React showing old data until a second F5.
  return refreshPublicGet<T>(key, path, params, ttlMs);
}

export const edututorApi = {
  // Nội dung công khai
  async banners() { return cachedGet<Banner[]>("/v1/banners/", undefined, 30_000); },
  async blogs(params?: { page?: number; page_size?: number; category?: string; search?: string }) {
    return page<BlogPost>(await cachedGet("/v1/blog/", params, 30_000));
  },
  async blog(slug: string) { return cachedGet<BlogPostDetail>(`/v1/blog/${encodeURIComponent(slug)}/`, undefined, 30_000); },
  async blogCategories() { return cachedGet<BlogCategory[]>("/v1/blog/categories/", undefined, 30_000); },
  async sendContact(payload: { parent_name: string; email: string; phone: string; grade?: string; subject_id?: number | null; province_id?: number | null; ward_id?: number | null; teaching_mode?: "online" | "offline" | "both"; needs_description: string }) {
    return (await api.post<{ message: string }>("/v1/contacts/", payload)).data;
  },

  // Môn học và địa giới
  async subjects(params?: { page?: number; page_size?: number; category?: string; search?: string }) {
    return page<Subject>(await cachedGet("/v1/subjects/", params, 30_000));
  },
  async subjectCategories() { return cachedGet("/v1/subjects/categories/", undefined, 30_000); },
  async subject(slug: string) { return cachedGet<Subject>(`/v1/subjects/${encodeURIComponent(slug)}/`, undefined, 30_000); },
  async subjectTutors(slug: string, params?: { page?: number; page_size?: number }) {
    return page<PublicTutor>(await cachedGet(`/v1/subjects/${encodeURIComponent(slug)}/tutors/`, params, 30_000));
  },
  async provinces() { return cachedGet<Province[]>("/v1/geography/provinces/", undefined, 10 * 60_000); },
  async wards(provinceSlug: string) { return cachedGet<Ward[]>(`/v1/geography/provinces/${encodeURIComponent(provinceSlug)}/wards/`, undefined, 10 * 60_000); },
  async provinceArea(provinceSlug: string) { return cachedGet(`/v1/geography/areas/${encodeURIComponent(provinceSlug)}/`, undefined, 10 * 60_000); },
  async wardArea(provinceSlug: string, wardSlug: string) { return cachedGet(`/v1/geography/areas/${encodeURIComponent(provinceSlug)}/${encodeURIComponent(wardSlug)}/`, undefined, 10 * 60_000); },

  // Tuyển dụng, nhận lớp và thời gian rảnh của gia sư
  async tutorJobs(params?: { page?: number; page_size?: number; search?: string; subject?: string; province?: string; ward?: string; posted_by?: "admin" | "parent" | "student" | "requester"; teaching_mode?: "online" | "offline" | "both" }) {
    return page<TutorJob>(await cachedGet("/v1/tutors/jobs/", params, 30_000));
  },
  async tutors(params?: { page?: number; page_size?: number; subject?: string; grade?: "primary" | "secondary" | "high-school" | "exam-prep"; province?: string; ward?: string; teaching_mode?: "online" | "offline" | "both"; search?: string }) {
    return page<PublicTutor>(await cachedGet("/v1/tutors/", params, 30_000));
  },
  async tutor(slug: string) { return cachedGet<PublicTutor>(`/v1/tutors/${encodeURIComponent(slug)}/`, undefined, 30_000); },
  async tutorJob(slug: string) { return cachedGet<TutorJob>(`/v1/tutors/jobs/${encodeURIComponent(slug)}/`, undefined, 15_000); },
  async applyForTutorJob(slug: string, payload: { cover_letter?: string }) { return (await api.post(`/v1/tutors/jobs/${encodeURIComponent(slug)}/apply/`, payload)).data; },
  async myTutorJobApplications() { return dedupedApiGet<TutorJobApplication[]>("/v1/tutors/jobs/applications/mine/"); },
  async myPostedClassApplications() { return dedupedApiGet<PostedClassWithApplications[]>("/v1/tutors/jobs/requests/mine/applications/"); },
  async decidePostedClassApplication(applicationId: number, status: "accepted" | "rejected") {
    const response = await api.patch<PostedClassWithApplications>(`/v1/tutors/jobs/requests/mine/applications/${applicationId}/`, { status });
    if (status === "accepted") invalidatePublicCache("/v1/tutors/jobs/");
    return response.data;
  },
  async createTutorRequest(payload: { subject_id: number; province_id?: number | null; ward_id?: number | null; title: string; description: string; grade?: string; budget_min?: number | null; budget_max?: number | null; schedule_expect?: string; teaching_mode?: "online" | "offline" | "both" }) {
    return (await api.post<TutorJob>("/v1/tutors/requests/", payload)).data;
  },
  async submitTutorApplication(payload: FormData) {
    return (await api.post("/v1/tutors/applications/", payload, {
      headers: { "Content-Type": "multipart/form-data" },
      // Recruitment applications are public; do not attach an unrelated
      // learner/tutor token and trigger a CORS preflight for this upload.
      _edututorSkipAuth: true,
    } as EduTutorRequestConfig)).data;
  },
  async tutorAvailability(slug: string) { return cachedGet<TutorAvailability>(`/v1/tutors/${encodeURIComponent(slug)}/availability/`, undefined, 30_000); },
  async tutorLogin(payload: { email: string; password: string }) {
    return (await api.post("/v1/tutors/auth/login/", payload, {
      _edututorSkipAuth: true,
    } as EduTutorRequestConfig)).data;
  },
  async refreshTutorSession(refresh: string) {
    return (await api.post("/v1/tutors/auth/refresh/", { refresh }, {
      _edututorSkipAuth: true,
      _edututorSilentToast: true,
    } as EduTutorRequestConfig)).data;
  },
  async myTutorAvailability() { return dedupedApiGet<TutorAvailability>("/v1/tutors/me/availability/"); },
  async updateMyTutorAvailability(slots: TutorAvailability["slots"]) { return (await api.put<TutorAvailability>("/v1/tutors/me/availability/", { slots })).data; },
  async tutorTrialSession() { return dedupedApiGet<TutorTrialSession>("/v1/tutors/auth/trial-session/"); },
  async tutorSubjectChangeRequests() { return dedupedApiGet<Array<TutorSubjectChangeRequest>>("/v1/tutors/auth/subject-change-requests/"); },
  async requestTutorSubjectChange(payload: { subject_id: number; action: "add" | "remove" | "update_price"; level?: string; price_per_hour?: number | null; note?: string }) {
    return (await api.post<TutorSubjectChangeRequest>(
      "/v1/tutors/auth/subject-change-requests/",
      payload,
      { _edututorSilentToast: true } as EduTutorRequestConfig,
    )).data;
  },

  // Lịch học và hồ sơ
  async lessons() { return page(await dedupedApiGet("/v1/lessons/")); },
  async createLesson(payload: Record<string, unknown>) { return (await api.post("/v1/lessons/", payload)).data; },
  async inviteTutor(slug: string, payload: { contact_name: string; contact_phone: string; student_name?: string; grade_subject?: string; message?: string }) {
    return (await api.post<{ id: number; status: string; email_sent: boolean; message: string }>(
      `/v1/lessons/invite/${encodeURIComponent(slug)}/`,
      payload,
      { timeout: 30_000 },
    )).data;
  },
  async updateLessonStatus(id: number | string, status: string) {
    return (await api.patch(`/v1/lessons/${id}/`, { status }, {
      // The tutor portal renders the API's precise workflow reason below;
      // avoid a second generic global toast for the same failed action.
      _edututorSilentToast: true,
    } as EduTutorRequestConfig)).data;
  },
  async proposeLesson(id: number | string, payload: Record<string, unknown>) {
    return (await api.put(`/v1/lessons/${id}/proposal/`, payload, {
      _edututorSilentToast: true,
    } as EduTutorRequestConfig)).data;
  },
  async lessonSessions() { return dedupedApiGet<LessonSession[]>("/v1/lessons/sessions/"); },
  async markLessonAttendance(id: string, status: "completed" | "no_show") { return (await api.patch<LessonSession>(`/v1/lessons/sessions/${id}/attendance/`, { status })).data; },
  async account() { return dedupedApiGet("/v1/accounts/me/"); },
  async accountProfile() { return dedupedApiGet("/v1/accounts/profile/"); },
  async updateAccountProfile(payload: FormData | Record<string, unknown>) { return (await api.patch("/v1/accounts/profile/", payload, payload instanceof FormData ? { headers: { "Content-Type": "multipart/form-data" } } : undefined)).data; },
  // The dialog shows the refusal reason itself, so no second generic toast.
  async deleteAccount(password: string) { return (await api.delete<{ message: string }>("/v1/accounts/me/", { data: { password }, _edututorSilentToast: true } as EduTutorRequestConfig)).data; },
  async changeAccountPassword(payload: { current_password: string; new_password: string; confirm_password: string }) { return (await api.post("/v1/accounts/password/change/", payload)).data; },
  async tutorAccount() { return dedupedApiGet("/v1/tutors/auth/me/"); },
  async tutorProfile() { return dedupedApiGet("/v1/tutors/auth/profile/"); },
  async updateTutorProfile(payload: FormData | Record<string, unknown>) { return (await api.patch("/v1/tutors/auth/profile/", payload, payload instanceof FormData ? { headers: { "Content-Type": "multipart/form-data" } } : undefined)).data; },
  async changeTutorPassword(payload: { current_password: string; new_password: string; confirm_password: string }) { return (await api.post("/v1/tutors/auth/change-password/", payload)).data; },

  // Thông báo
  async notifications(pageNumber = 1) { return page<ActorNotification>(await dedupedApiGet("/v1/notifications/me/", { params: { page: pageNumber } })); },
  async readNotification(id: number) { return (await api.post(`/v1/notifications/me/${id}/read/`)).data; },
  async readAllNotifications() { return (await api.post("/v1/notifications/me/read-all/")).data; },
  async tutorNotifications(pageNumber = 1) { return page<ActorNotification>(await dedupedApiGet("/v1/notifications/tutor/me/", { params: { page: pageNumber } })); },
  async readTutorNotification(id: number) { return (await api.post(`/v1/notifications/tutor/me/${id}/read/`)).data; },
  async readAllTutorNotifications() { return (await api.post("/v1/notifications/tutor/me/read-all/")).data; },

  // Học phí, lương gia sư và hóa đơn
  async payments() { return dedupedApiGet<Payment[]>("/v1/payments/me/"); },
  async payment(id: number) { return dedupedApiGet<PaymentDetail>(`/v1/payments/me/${id}/`); },
  async beginPayment(id: number, payload: { method: PaymentTransaction["method"] }) { return (await api.post<PaymentTransaction>(`/v1/payments/me/${id}/pay/`, payload)).data; },
  async tutorEarnings(month?: string) { return dedupedApiGet<TutorEarnings>("/v1/payments/tutor/earnings/", { params: month ? { month } : {} }); },
  async tutorPayouts() { return dedupedApiGet<TutorPayout[]>("/v1/payments/tutor/payouts/"); },
  async invoices() { return page(await dedupedApiGet("/v1/invoices/me/")); },
  async invoice(invoiceNo: string) { return dedupedApiGet(`/v1/invoices/me/${encodeURIComponent(invoiceNo)}/`); },

  // Đánh giá và khiếu nại
  async myReviews() { return dedupedApiGet<TutorReview[]>("/v1/feedback/reviews/"); },
  async createReview(payload: { lesson_id: number; rating: number; comment?: string }) {
    return (await api.post<TutorReview>("/v1/feedback/reviews/", payload)).data;
  },
  async tutorReviews(slug: string, params?: { page?: number; page_size?: number }) {
    return page<TutorReview>(await cachedGet(`/v1/feedback/reviews/tutors/${encodeURIComponent(slug)}/`, params, 30_000));
  },
  async tutorQuestions(slug: string, params?: { page?: number; page_size?: number }) {
    return page<TutorQuestion>(await cachedGet(`/v1/feedback/questions/tutors/${encodeURIComponent(slug)}/`, params, 30_000));
  },
  async createTutorQuestion(slug: string, payload: { content: string }) {
    return (await api.post<TutorQuestion>(`/v1/feedback/questions/tutors/${encodeURIComponent(slug)}/`, payload)).data;
  },
  async tutorQuestionInbox() {
    return dedupedApiGet<TutorQuestion[]>("/v1/feedback/questions/tutor/me/");
  },
  async answerTutorQuestion(id: number, payload: { answer: string }) {
    return (await api.patch<TutorQuestion>(`/v1/feedback/questions/tutor/me/${id}/answer/`, payload)).data;
  },
  async complaints() { return dedupedApiGet<Complaint[]>("/v1/feedback/complaints/me/"); },
  async createComplaint(payload: ComplaintPayload) { return (await api.post<Complaint>("/v1/feedback/complaints/me/", payload)).data; },
  async tutorComplaints() { return dedupedApiGet<Complaint[]>("/v1/feedback/complaints/tutor/me/"); },
  async createTutorComplaint(payload: ComplaintPayload) { return (await api.post<Complaint>("/v1/feedback/complaints/tutor/me/", payload)).data; },
};
