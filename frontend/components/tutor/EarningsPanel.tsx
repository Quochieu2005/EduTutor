"use client";

import { useCallback, useState } from "react";
import { edututorApi } from "@/lib/edututor-api";
import { Empty, fieldClassName, formatDate, formatMoney, formatMonth, PanelHeading, Pending, useLoad } from "@/components/account/shared";

const currentMonth = () => new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Ho_Chi_Minh" }).slice(0, 7);

export function EarningsPanel() {
  const [month, setMonth] = useState(currentMonth);
  const load = useCallback(() => Promise.all([edututorApi.tutorEarnings(month), edututorApi.tutorPayouts()]), [month]);
  const { data, error, reload } = useLoad(load);

  return <div className="space-y-5">
    <PanelHeading title="Lương" text="Buổi đã dạy, hoa hồng và số tiền EduTutor trả cho bạn.">
      <label className="text-sm font-semibold">Tháng
        <input type="month" value={month} onChange={(event) => { if (event.target.value) setMonth(event.target.value); }} className={`${fieldClassName} h-10`} />
      </label>
    </PanelHeading>
    {!data ? <Pending error={error} onRetry={reload} /> : <>
      <dl className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{[
        ["Buổi đã dạy", data[0].completed_lesson_count],
        ["Học viên", data[0].student_count],
        ["Học phí thỏa thuận", formatMoney(data[0].agreed_tuition)],
        ["Hoa hồng EduTutor", formatMoney(data[0].commission_amount)],
        ["Lương được nhận", formatMoney(data[0].payable_salary)],
        ["Đã trả", formatMoney(data[0].paid_salary)],
        ["Còn chờ trả", formatMoney(data[0].pending_salary)],
      ].map(([label, value]) => <div key={label} className="rounded-xl border border-slate-100 bg-slate-50 p-4"><dt className="text-xs text-slate-500">{label}</dt><dd className="mt-1 text-xl font-black">{value}</dd></div>)}</dl>
      <p className="text-xs text-slate-500">Lương và hoa hồng chỉ được tính sau khi Admin lập hóa đơn cho các buổi đã dạy trong tháng.</p>
      <div className="space-y-3">
        <h3 className="text-sm font-bold">Các khoản chi trả</h3>
        {data[1].length ? data[1].map((payout) => <article key={payout.payment_id} className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-slate-200 p-4">
          <div><p className="font-bold text-slate-900">{formatMonth(payout.billing_month)} · {payout.student}</p><p className="mt-1 text-xs text-slate-500">{payout.code} · {payout.lesson_count} buổi · Học phí {formatMoney(payout.agreed_tuition)} · Hoa hồng {formatMoney(payout.commission_amount)}</p><p className="text-xs text-slate-500">Học viên {payout.tuition_status === "paid" ? "đã đóng học phí" : "chưa đóng học phí"}</p></div>
          <div className="text-right"><p className="text-lg font-black">{formatMoney(payout.payout_amount)}</p><span className={`rounded-full px-2.5 py-1 text-xs font-bold ${payout.payout_status === "paid" ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-700"}`}>{payout.payout_status === "paid" ? `Đã trả${payout.paid_at ? ` ${formatDate(payout.paid_at)}` : ""}` : "Chưa trả"}</span></div>
        </article>) : <Empty>Chưa có khoản chi trả nào.</Empty>}
      </div>
    </>}
  </div>;
}
