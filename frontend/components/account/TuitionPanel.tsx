"use client";

import { useCallback, useState } from "react";
import { edututorApi, type Payment, type PaymentTransaction } from "@/lib/edututor-api";
import { EDUTUTOR_HOTLINE } from "@/lib/contact";
import { Empty, formatDate, formatMoney, formatMonth, PanelHeading, Pending, useLoad } from "./shared";

const statusText: Record<Payment["status"], string> = { pending: "Chờ thanh toán", paid: "Đã thanh toán", failed: "Thanh toán lỗi", refunded: "Đã hoàn tiền" };
const methodText: Record<PaymentTransaction["method"], string> = { cash: "tiền mặt", bank_transfer: "chuyển khoản", momo: "MoMo", zalopay: "ZaloPay", vnpay: "VNPay" };
// Only methods EduTutor can settle by hand; no payment gateway is connected.
const offered: PaymentTransaction["method"][] = ["bank_transfer", "cash"];

function PaymentDetails({ id }: { id: number }) {
  const load = useCallback(() => edututorApi.payment(id), [id]);
  const { data, error, reload } = useLoad(load);
  const [saving, setSaving] = useState(false);
  if (!data) return <Pending error={error} onRetry={reload} />;
  const waiting = data.transactions.find((item) => item.status === "pending");

  const pay = async (method: PaymentTransaction["method"]) => {
    setSaving(true);
    try {
      await edututorApi.beginPayment(id, { method });
      reload();
    } catch {
      // The shared API toast already explains why.
    } finally {
      setSaving(false);
    }
  };

  return <div className="mt-4 space-y-3 border-t border-slate-100 pt-4 text-sm">
    <ul className="divide-y divide-slate-100">{data.items.map((item) => <li key={item.lesson_id} className="flex justify-between gap-3 py-2">
      <span>{formatDate(item.session_date)} · {item.subject}</span><span className="font-semibold">{formatMoney(item.amount)}</span>
    </li>)}</ul>
    {data.status === "pending" && (waiting
      ? <div role="status" className="rounded-xl bg-blue-50 p-4 text-blue-900">
        <p>Bạn đã chọn trả bằng <strong>{methodText[waiting.method]}</strong> số tiền <strong>{formatMoney(waiting.amount)}</strong>.</p>
        {waiting.payment_reference && <p className="mt-1">Mã khi nộp tiền: <strong className="select-all">{waiting.payment_reference}</strong></p>}
        <p className="mt-1">Gọi {EDUTUTOR_HOTLINE} để nhận hướng dẫn nộp tiền. Hóa đơn chuyển sang “Đã thanh toán” sau khi EduTutor xác nhận đã nhận.</p>
      </div>
      : <div className="flex flex-wrap justify-end gap-2">{offered.map((method) => <button key={method} type="button" disabled={saving} onClick={() => void pay(method)} className="rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-bold text-white hover:bg-blue-700 disabled:opacity-60">Trả bằng {methodText[method]}</button>)}</div>)}
  </div>;
}

export function TuitionPanel() {
  const load = useCallback(() => edututorApi.payments(), []);
  const { data, error, reload } = useLoad(load);
  const [openId, setOpenId] = useState<number | null>(null);

  return <div className="space-y-4">
    <PanelHeading title="Học phí" text="Hóa đơn học phí theo tháng và cách thanh toán." />
    {!data ? <Pending error={error} onRetry={reload} /> : data.length === 0 ? <Empty>Bạn chưa có hóa đơn học phí nào.</Empty> : data.map((payment) => <article key={payment.id} className="rounded-xl border border-slate-200 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div><h3 className="font-bold text-slate-900">{formatMonth(payment.billing_month)} · {payment.tutor}</h3><p className="mt-1 text-xs text-slate-500">{payment.code} · {payment.student} · {payment.lesson_count} buổi</p></div>
        <div className="text-right"><p className="text-lg font-black text-slate-900">{formatMoney(payment.total_amount)}</p><span className={`rounded-full px-2.5 py-1 text-xs font-bold ${payment.status === "paid" ? "bg-emerald-50 text-emerald-700" : payment.status === "pending" ? "bg-amber-50 text-amber-700" : "bg-rose-50 text-rose-700"}`}>{statusText[payment.status]}</span></div>
      </div>
      <button type="button" aria-expanded={openId === payment.id} onClick={() => setOpenId(openId === payment.id ? null : payment.id)} className="mt-3 text-sm font-bold text-blue-600 hover:text-blue-700">{openId === payment.id ? "Ẩn chi tiết" : payment.status === "pending" ? "Xem chi tiết & thanh toán" : "Xem chi tiết"}</button>
      {openId === payment.id && <PaymentDetails id={payment.id} />}
    </article>)}
  </div>;
}
