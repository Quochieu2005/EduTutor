"use client";

import { useCallback, useState } from "react";
import { edututorApi } from "@/lib/edututor-api";
import { PaginationControls } from "@/components/PaginationControls";
import { Empty, PanelHeading, Pending, useLoad } from "./shared";

const PAGE_SIZE = 20;

export function NotificationPanel({ actor }: { actor: "learner" | "tutor" }) {
  const [page, setPage] = useState(1);
  const tutor = actor === "tutor";
  const load = useCallback(() => tutor ? edututorApi.tutorNotifications(page) : edututorApi.notifications(page), [page, tutor]);
  const { data, error, reload } = useLoad(load);

  // A failed write already raises the shared error toast.
  const markRead = async (id?: number) => {
    try {
      if (id === undefined) await (tutor ? edututorApi.readAllTutorNotifications() : edututorApi.readAllNotifications());
      else await (tutor ? edututorApi.readTutorNotification(id) : edututorApi.readNotification(id));
      reload();
    } catch {}
  };

  return <div className="space-y-4">
    <PanelHeading title="Thông báo" text="Tất cả thông báo gửi đến tài khoản của bạn.">
      {data?.results.some((item) => !item.is_read) && <button type="button" onClick={() => void markRead()} className="rounded-xl border border-blue-200 px-4 py-2 text-sm font-bold text-blue-600 hover:bg-blue-50">Đánh dấu đã đọc tất cả</button>}
    </PanelHeading>
    {!data ? <Pending error={error} onRetry={reload} /> : data.results.length === 0 ? <Empty>Bạn chưa có thông báo nào.</Empty> : <>
      <ul className="space-y-2">{data.results.map((item) => <li key={item.id} className={`rounded-xl border p-4 ${item.is_read ? "border-slate-200" : "border-blue-200 bg-blue-50/60"}`}>
        <div className="flex flex-wrap items-start justify-between gap-2">
          <p className="font-bold text-slate-900">{item.title}</p>
          {!item.is_read && <button type="button" onClick={() => void markRead(item.id)} className="text-xs font-bold text-blue-600 hover:text-blue-700">Đánh dấu đã đọc</button>}
        </div>
        <p className="mt-1 whitespace-pre-line break-words text-sm text-slate-700">{item.message}</p>
        {item.sent_at && <p className="mt-2 text-xs text-slate-400">{new Date(item.sent_at).toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh", hour12: false })}</p>}
      </li>)}</ul>
      <PaginationControls page={page} totalPages={Math.ceil(data.count / PAGE_SIZE)} onPageChange={setPage} />
    </>}
  </div>;
}
