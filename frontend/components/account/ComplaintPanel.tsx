"use client";

import { useCallback, useState } from "react";
import { edututorApi, type Complaint, type ComplaintPayload } from "@/lib/edututor-api";
import { toast } from "@/lib/toast";
import { Empty, fieldClassName, formatDate, PanelHeading, Pending, useLoad } from "./shared";

const statusText: Record<Complaint["status"], string> = { new: "Mới gửi", processing: "Đang xử lý", resolved: "Đã giải quyết", rejected: "Từ chối" };
const statusTone: Record<Complaint["status"], string> = { new: "bg-amber-50 text-amber-700", processing: "bg-blue-50 text-blue-700", resolved: "bg-emerald-50 text-emerald-700", rejected: "bg-rose-50 text-rose-700" };
const targetText: Record<Complaint["target_type"], string> = { lesson: "Buổi học", tutor: "Gia sư", student: "Học viên", payment: "Học phí / lương", other: "Vấn đề khác" };
const emptyForm: ComplaintPayload = { target_type: "lesson", target_label: "", content: "" };

export function ComplaintPanel({ actor }: { actor: "learner" | "tutor" }) {
  const tutor = actor === "tutor";
  const load = useCallback(() => tutor ? edututorApi.tutorComplaints() : edututorApi.complaints(), [tutor]);
  const { data, error, reload } = useLoad(load);
  const [form, setForm] = useState<ComplaintPayload>(emptyForm);
  const [saving, setSaving] = useState(false);
  const targets: Complaint["target_type"][] = tutor ? ["lesson", "student", "payment", "other"] : ["lesson", "tutor", "payment", "other"];

  const send = async (event: React.FormEvent) => {
    event.preventDefault();
    setSaving(true);
    try {
      await (tutor ? edututorApi.createTutorComplaint(form) : edututorApi.createComplaint(form));
      setForm(emptyForm);
      toast.success("Đã gửi khiếu nại. EduTutor sẽ phản hồi tại đây.");
      reload();
    } catch {
      // The shared API toast already explains why.
    } finally {
      setSaving(false);
    }
  };

  return <div className="space-y-5">
    <PanelHeading title="Khiếu nại" text="Gửi vấn đề cần EduTutor xử lý và theo dõi kết quả." />
    <form onSubmit={send} className="grid gap-3 rounded-xl border border-slate-200 p-4 sm:grid-cols-2">
      <label className="text-sm font-semibold">Khiếu nại về
        <select value={form.target_type} onChange={(event) => setForm((current) => ({ ...current, target_type: event.target.value as Complaint["target_type"] }))} className={`${fieldClassName} h-11`}>
          {targets.map((value) => <option key={value} value={value}>{targetText[value]}</option>)}
        </select>
      </label>
      <label className="text-sm font-semibold">Tiêu đề
        <input required maxLength={250} value={form.target_label} onChange={(event) => setForm((current) => ({ ...current, target_label: event.target.value }))} className={`${fieldClassName} h-11`} placeholder="Ví dụ: Buổi Toán ngày 12/12" />
      </label>
      <label className="text-sm font-semibold sm:col-span-2">Nội dung (ít nhất 10 ký tự)
        <textarea required minLength={10} maxLength={3000} rows={4} value={form.content} onChange={(event) => setForm((current) => ({ ...current, content: event.target.value }))} className={`${fieldClassName} py-2`} />
      </label>
      <div className="flex justify-end sm:col-span-2"><button disabled={saving} className="rounded-xl bg-blue-600 px-5 py-2.5 text-sm font-bold text-white hover:bg-blue-700 disabled:opacity-60">{saving ? "Đang gửi..." : "Gửi khiếu nại"}</button></div>
    </form>
    {!data ? <Pending error={error} onRetry={reload} /> : data.length === 0 ? <Empty>Bạn chưa gửi khiếu nại nào.</Empty> : <ul className="space-y-3">{data.map((item) => <li key={item.id} className="rounded-xl border border-slate-200 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div><p className="font-bold text-slate-900">{item.target_label}</p><p className="text-xs text-slate-500">{targetText[item.target_type]} · {formatDate(item.created_at)}</p></div>
        <span className={`rounded-full px-2.5 py-1 text-xs font-bold ${statusTone[item.status]}`}>{statusText[item.status]}</span>
      </div>
      <p className="mt-2 whitespace-pre-line break-words text-sm text-slate-700">{item.content}</p>
      {item.response_message && <p className="mt-3 whitespace-pre-line rounded-lg bg-blue-50 p-3 text-sm text-blue-900"><strong>EduTutor phản hồi:</strong> {item.response_message}</p>}
    </li>)}</ul>}
  </div>;
}
