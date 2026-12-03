import type { ClassListing } from "@/lib/presentation-models";
import type { TutorJob } from "@/lib/edututor-api";

const vnd = new Intl.NumberFormat("vi-VN");

function formatBudget(minimum: number | null, maximum: number | null): string {
  if (minimum != null && maximum != null && minimum !== maximum) {
    return `${vnd.format(minimum)} – ${vnd.format(maximum)} VNĐ/tháng`;
  }
  if (minimum != null && maximum == null) return `Từ ${vnd.format(minimum)} VNĐ/tháng`;
  if (maximum != null && minimum == null) return `Đến ${vnd.format(maximum)} VNĐ/tháng`;
  return maximum == null ? "Thỏa thuận" : `${vnd.format(maximum)} VNĐ/tháng`;
}

/** Maps the public recruitment API contract to the existing class presentation. */
export function toClassPresentation(job: TutorJob): ClassListing {
  const location = [job.ward?.name, job.district?.name, job.province?.name].filter(Boolean).join(", ");
  const budget = job.budget_max ?? job.budget_min ?? 0;
  return {
    id: job.slug, postedByType: job.posted_by_type, code: job.slug.toUpperCase(), title: job.title,
    status: job.status === "open" ? "needing" : "with", category: "exam-prep", categoryName: "Lớp cần gia sư",
    grade: job.grade ?? "Theo thỏa thuận", gradeLevel: "other", subject: job.subject.name,
    address: location || "Trực tuyến", city: job.province?.name ?? "Trực tuyến", fee: formatBudget(job.budget_min, job.budget_max), feeValue: budget,
    schedule: job.schedule_expect ?? "Thỏa thuận sau khi kết nối",
    teachingMode: job.teaching_mode || "both", requirements: job.description || "Chưa có yêu cầu bổ sung.",
    description: job.description, contact: "EduTutor", postedDate: new Intl.DateTimeFormat("vi-VN").format(new Date(job.created_at)),
    contractFee: "Theo thỏa thuận", applicationsCount: job.applications_count ?? 0,
  };
}
