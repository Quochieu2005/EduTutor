"use client";

export type RequestStatus = "pending" | "approved" | "rejected";

export interface EnrollmentRequest {
  id: string;
  userId: string;
  userEmail: string;
  tutorId: string;
  tutorName: string;
  classId: string;
  classTitle: string;
  subject: string;
  grade: string;
  teachingMode: "online" | "offline" | "both";
  schedule: string;
  address: string;
  studentName: string;
  gender: "male" | "female" | "other";
  age: number;
  parentPhone: string;
  studentPhone: string;
  status: RequestStatus;
  createdAt: string;
}

export interface TutorApplication {
  id: string;
  userId: string;
  userEmail: string;
  fullName: string;
  subject: string;
  grades: string;
  city: string;
  teachingMode: "online" | "offline" | "both";
  experience: number;
  desiredFee: string;
  bio: string;
  status: RequestStatus;
  assignedTutorId?: string;
  createdAt: string;
}

export interface TeachingScheduleItem {
  id: string;
  day: 2 | 3 | 4 | 5 | 6 | 7 | 8;
  period: "morning" | "afternoon";
  time: string;
  subject: string;
  grade: string;
  teachingMode: "online" | "offline" | "both";
  address?: string;
}

const ENROLLMENT_KEY = "edututor.demo.enrollments.v1";
const TUTOR_APPLICATION_KEY = "edututor.demo.tutor-applications.v1";
export const PORTAL_STORE_EVENT = "edututor:portal-store-changed";

function readList<T>(key: string): T[] {
  if (typeof window === "undefined") return [];
  try {
    const value = window.localStorage.getItem(key);
    return value ? (JSON.parse(value) as T[]) : [];
  } catch {
    return [];
  }
}

function writeList<T>(key: string, value: T[]) {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(key, JSON.stringify(value));
  window.dispatchEvent(new Event(PORTAL_STORE_EVENT));
}

function createId(prefix: string) {
  const randomPart =
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `${prefix}-${randomPart}`;
}

export function getEnrollmentRequests(): EnrollmentRequest[] {
  return readList<EnrollmentRequest>(ENROLLMENT_KEY);
}

export function getEnrollmentRequestsForUser(userId: string): EnrollmentRequest[] {
  return getEnrollmentRequests().filter((request) => request.userId === userId);
}

export function addEnrollmentRequest(
  input: Omit<EnrollmentRequest, "id" | "status" | "createdAt">,
): EnrollmentRequest {
  const request: EnrollmentRequest = {
    ...input,
    id: createId("enrollment"),
    status: "pending",
    createdAt: new Date().toISOString(),
  };
  writeList(ENROLLMENT_KEY, [request, ...getEnrollmentRequests()]);
  return request;
}

export function updateEnrollmentStatus(id: string, status: RequestStatus) {
  writeList(
    ENROLLMENT_KEY,
    getEnrollmentRequests().map((request) =>
      request.id === id ? { ...request, status } : request,
    ),
  );
}

export function getTutorApplications(): TutorApplication[] {
  return readList<TutorApplication>(TUTOR_APPLICATION_KEY);
}

export function getTutorApplicationForUser(userId: string): TutorApplication | undefined {
  return getTutorApplications().find((application) => application.userId === userId);
}

export function saveTutorApplication(
  input: Omit<TutorApplication, "id" | "status" | "createdAt">,
): TutorApplication {
  const existing = getTutorApplicationForUser(input.userId);
  const application: TutorApplication = {
    ...input,
    id: existing?.id ?? createId("tutor-application"),
    status: existing?.status ?? "pending",
    assignedTutorId: existing?.assignedTutorId,
    createdAt: existing?.createdAt ?? new Date().toISOString(),
  };
  const next = getTutorApplications().filter((item) => item.userId !== input.userId);
  writeList(TUTOR_APPLICATION_KEY, [application, ...next]);
  return application;
}

export function updateTutorApplicationStatus(
  id: string,
  status: RequestStatus,
  assignedTutorId?: string,
) {
  writeList(
    TUTOR_APPLICATION_KEY,
    getTutorApplications().map((application) =>
      application.id === id
        ? {
            ...application,
            status,
            assignedTutorId:
              status === "approved"
                ? assignedTutorId || application.assignedTutorId || "tut-1"
                : application.assignedTutorId,
          }
        : application,
    ),
  );
}

export function isApprovedTutor(userId?: string | null): boolean {
  if (!userId) return false;
  return getTutorApplicationForUser(userId)?.status === "approved";
}

/** Tutors' own numbers are private and not exposed by the public API; the platform hotline is shown instead. */
export const EDUTUTOR_HOTLINE = "0931 44 9696";

export function getTutorPhone(tutorId: string): string {
  void tutorId;
  return EDUTUTOR_HOTLINE;
}

export function getTutorPhoneForClass(classItem: {
  tutorId?: string;
  tutorName?: string;
}): string {
  return getTutorPhone(classItem.tutorId ?? "");
}

export function hasUserEnrolledInClass(
  userId: string | undefined | null,
  classIdOrCode: string,
): boolean {
  if (!userId) return false;
  const requests = getEnrollmentRequestsForUser(userId);
  const target = classIdOrCode.toLowerCase();
  return requests.some(
    (r) =>
      r.classId.toLowerCase() === target ||
      (r.classTitle && r.classTitle.toLowerCase().includes(target)),
  );
}

export function buildDemoTeachingSchedule(
  application: TutorApplication,
): TeachingScheduleItem[] {
  const address = application.teachingMode === "online" ? undefined : application.city;
  return [
    {
      id: `${application.id}-schedule-1`,
      day: 2,
      period: "morning",
      time: "08:00–09:30",
      subject: application.subject,
      grade: application.grades,
      teachingMode: application.teachingMode,
      address,
    },
    {
      id: `${application.id}-schedule-2`,
      day: 4,
      period: "afternoon",
      time: "14:00–15:30",
      subject: application.subject,
      grade: application.grades,
      teachingMode: application.teachingMode,
      address,
    },
    {
      id: `${application.id}-schedule-3`,
      day: 7,
      period: "morning",
      time: "09:00–10:30",
      subject: application.subject,
      grade: application.grades,
      teachingMode: application.teachingMode,
      address,
    },
  ];
}

// ---------------- Class Application Store ("Đề nghị dạy") ----------------
export interface ClassApplication {
  id: string;
  classId: string;
  classCode: string;
  classTitle: string;
  userId: string;
  userName: string;
  userEmail: string;
  userPhone: string;
  note?: string;
  status: "pending" | "approved" | "rejected";
  createdAt: string;
}

const CLASS_APPLICATIONS_KEY = "edututor.demo.class-applications.v1";

export function getClassApplications(): ClassApplication[] {
  return readList<ClassApplication>(CLASS_APPLICATIONS_KEY);
}

export function getClassApplicationsForUser(userId: string): ClassApplication[] {
  return getClassApplications().filter((app) => app.userId === userId);
}

export function hasUserAppliedForClass(userId: string | undefined | null, classIdOrCode: string): boolean {
  if (!userId) return false;
  const apps = getClassApplicationsForUser(userId);
  const target = classIdOrCode.toLowerCase();
  return apps.some((a) => a.classId.toLowerCase() === target || a.classCode.toLowerCase() === target);
}

export function addClassApplication(
  input: Omit<ClassApplication, "id" | "status" | "createdAt">
): ClassApplication {
  const newApp: ClassApplication = {
    ...input,
    id: createId("app"),
    status: "pending",
    createdAt: new Date().toISOString(),
  };
  writeList(CLASS_APPLICATIONS_KEY, [newApp, ...getClassApplications()]);
  return newApp;
}

// ---------------- Tutor Hire / Consult Request Store ("Mời dạy" / "Cần tư vấn") ----------------
export interface TutorDirectRequest {
  id: string;
  type: "hire" | "consult";
  tutorId: string;
  tutorName: string;
  contactName: string;
  contactPhone: string;
  studentName?: string;
  grade?: string;
  subject?: string;
  notes?: string;
  status: "pending" | "connected";
  createdAt: string;
}

const TUTOR_DIRECT_REQUESTS_KEY = "edututor.demo.tutor-direct-requests.v1";

export function getTutorDirectRequests(): TutorDirectRequest[] {
  return readList<TutorDirectRequest>(TUTOR_DIRECT_REQUESTS_KEY);
}

export function addTutorDirectRequest(
  input: Omit<TutorDirectRequest, "id" | "status" | "createdAt">
): TutorDirectRequest {
  const req: TutorDirectRequest = {
    ...input,
    id: createId("direct-req"),
    status: "pending",
    createdAt: new Date().toISOString(),
  };
  writeList(TUTOR_DIRECT_REQUESTS_KEY, [req, ...getTutorDirectRequests()]);
  return req;
}

