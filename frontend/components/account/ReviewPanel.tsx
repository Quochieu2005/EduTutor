"use client";

import { useCallback, useState } from "react";
import { edututorApi, type LessonSession } from "@/lib/edututor-api";
import { toast } from "@/lib/toast";
import { Empty, fieldClassName, formatDate, PanelHeading, Pending, useLoad } from "./shared";

const stars = (rating: number) => "★".repeat(rating) + "☆".repeat(5 - rating);

function ReviewForm({ session, onSent }: { session: LessonSession; onSent: () => void }) {
  const [rating, setRating] = useState(5);
  const [comment, setComment] = useState("");
  const [saving, setSaving] = useState(false);

  const send = async (event: React.FormEvent) => {
    event.preventDefault();
    setSaving(true);
    try {
      await edututorApi.createReview({ lesson_id: Number(session.id), rating, comment: comment.trim() });
      toast.success("Cảm ơn bạn đã đánh giá gia sư.");
      onSent();
    } catch {
      // The shared API toast already explains why.
    } finally {
      setSaving(false);
    }
  };

  return <form onSubmit={send} className="rounded-xl border border-slate-200 p-4">
    <p className="font-bold text-slate-900">{session.tutorName} · {session.subject}</p>
    <p className="text-xs text-slate-500">Buổi học ngày {formatDate(session.sessionDate)}, {session.startTime}–{session.endTime}</p>
    <div className="mt-3 grid gap-3 sm:grid-cols-[150px_minmax(0,1fr)_auto] sm:items-end">
      <label className="text-sm font-semibold">Số sao
        <select value={rating} onChange={(event) => setRating(Number(event.target.value))} className={`${fieldClassName} h-11`}>
          {[5, 4, 3, 2, 1].map((value) => <option key={value} value={value}>{value} sao</option>)}
        </select>
      </label>
      <label className="text-sm font-semibold">Nhận xét (không bắt buộc)
        <input maxLength={3000} value={comment} onChange={(event) => setComment(event.target.value)} className={`${fieldClassName} h-11`} />
      </label>
      <button disabled={saving} className="h-11 rounded-xl bg-blue-600 px-5 text-sm font-bold text-white hover:bg-blue-700 disabled:opacity-60">{saving ? "Đang gửi..." : "Gửi đánh giá"}</button>
    </div>
  </form>;
}

export function ReviewPanel() {
  const load = useCallback(() => Promise.all([edututorApi.lessonSessions(), edututorApi.myReviews()]), []);
  const { data, error, reload } = useLoad(load);
  const [sessions, reviews] = data ?? [[], []];
  const reviewed = new Set(reviews.map((item) => item.lesson_id));
  const waiting = sessions.filter((item) => item.status === "completed" && !reviewed.has(Number(item.id)));

  return <div className="space-y-5">
    <PanelHeading title="Đánh giá gia sư" text="Đánh giá được mở sau khi gia sư điểm danh buổi học đã hoàn thành." />
    {!data ? <Pending error={error} onRetry={reload} /> : <>
      <div className="space-y-3">
        <h3 className="text-sm font-bold">Buổi học chờ đánh giá</h3>
        {waiting.length ? waiting.map((session) => <ReviewForm key={session.id} session={session} onSent={reload} />) : <Empty>Không có buổi học nào đang chờ đánh giá.</Empty>}
      </div>
      <div className="space-y-3">
        <h3 className="text-sm font-bold">Đánh giá đã gửi</h3>
        {reviews.length ? reviews.map((review) => <article key={review.id} className="rounded-xl border border-slate-200 p-4 text-sm">
          <div className="flex flex-wrap justify-between gap-2"><p className="font-bold text-slate-900">{review.tutor}</p><p className="text-amber-500" aria-label={`${review.rating} trên 5 sao`}>{stars(review.rating)}</p></div>
          {review.comment && <p className="mt-1 break-words text-slate-700">{review.comment}</p>}
          {review.created_at && <p className="mt-1 text-xs text-slate-400">{formatDate(review.created_at)}</p>}
          {review.admin_reply && <p className="mt-3 rounded-lg bg-blue-50 p-3 text-blue-900"><strong>EduTutor phản hồi:</strong> {review.admin_reply}</p>}
        </article>) : <Empty>Bạn chưa gửi đánh giá nào.</Empty>}
      </div>
    </>}
  </div>;
}
