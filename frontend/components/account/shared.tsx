"use client";

import { useCallback, useEffect, useState } from "react";
import { apiErrorMessage } from "@/lib/api";

/** Loads one screen's data. `load` must be stable (module-level or useCallback). */
export function useLoad<T>(load: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  useEffect(() => {
    let cancelled = false;
    load().then((next) => {
      if (cancelled) return;
      setData(next);
      setError("");
    }).catch((reason) => {
      if (cancelled) return;
      // The API's own sentence ("chưa có hồ sơ học viên") beats a generic 403.
      const detail = (reason as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      setError(typeof detail === "string" ? detail : apiErrorMessage(reason));
    });
    return () => { cancelled = true; };
  }, [load, version]);
  const reload = useCallback(() => setVersion((current) => current + 1), []);
  return { data, error, reload };
}

export const formatMoney = (value: number) => `${new Intl.NumberFormat("vi-VN").format(value)}đ`;
export const formatDate = (value: string) => new Date(value.length === 10 ? `${value}T12:00:00` : value).toLocaleDateString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh" });
export const formatMonth = (value: string | null) => value ? `Tháng ${value.slice(5, 7)}/${value.slice(0, 4)}` : "Chưa rõ tháng";

export const fieldClassName = "mt-1.5 w-full rounded-xl border border-slate-200 bg-white px-3 text-sm font-normal outline-none focus:border-blue-500";

export function PanelHeading({ title, text, children }: { title: string; text: string; children?: React.ReactNode }) {
  return <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-4">
    <div><h2 className="text-xl font-bold">{title}</h2><p className="mt-1 text-sm text-slate-500">{text}</p></div>
    {children}
  </div>;
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <p className="rounded-xl bg-slate-50 px-4 py-8 text-center text-sm text-slate-500">{children}</p>;
}

/** Shown until data arrives. */
export function Pending({ error, onRetry }: { error: string; onRetry: () => void }) {
  if (!error) return <p className="py-8 text-center text-sm text-slate-500">Đang tải...</p>;
  return <div role="alert" className="rounded-xl bg-rose-50 px-4 py-6 text-center text-sm text-rose-700">
    <p>{error}</p>
    <button type="button" onClick={onRetry} className="mt-3 rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-xs font-bold">Thử lại</button>
  </div>;
}
