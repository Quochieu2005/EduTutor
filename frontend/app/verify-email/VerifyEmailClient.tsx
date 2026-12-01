"use client";

import Link from "@/components/AppLink";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { verifyEmail } from "@/lib/api";
import { saveAuthSession } from "@/lib/auth-session";

function failureMessage(error: unknown) {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === "string" ? detail : "Không thể xác minh email. Vui lòng thử lại.";
}

export function VerifyEmailClient({ token }: { token: string }) {
  const router = useRouter();
  const [state, setState] = useState<"working" | "failed">(token ? "working" : "failed");
  const [message, setMessage] = useState(token ? "" : "Liên kết xác minh không hợp lệ.");
  // React Strict Mode runs effects twice in development; the link is single-use.
  const started = useRef(false);

  useEffect(() => {
    if (!token || started.current) return;
    started.current = true;
    verifyEmail(token)
      .then((result) => {
        saveAuthSession({
          access: result.access,
          refresh: result.refresh,
          actorType: result.actor_type,
          account: result.account,
          source: "local",
        });
        router.replace("/Home");
        router.refresh();
      })
      .catch((reason) => {
        setMessage(failureMessage(reason));
        setState("failed");
      });
  }, [token, router]);

  return (
    <main className="grid min-h-screen place-items-center bg-slate-50 px-4 py-10 text-slate-900">
      <section className="w-full max-w-[460px] rounded-2xl border border-slate-200 bg-white p-8 text-center shadow-xl shadow-slate-200/80 sm:p-12">
        {state === "working" ? (
          <>
            <h1 className="text-2xl font-bold">Đang xác minh email...</h1>
            <p className="mt-3 text-sm text-slate-600">Vui lòng chờ trong giây lát.</p>
          </>
        ) : (
          <>
            <h1 className="text-2xl font-bold">Không thể xác minh</h1>
            <p role="alert" className="mt-3 text-sm text-rose-700">{message}</p>
            <p className="mt-4 text-sm text-slate-600">
              Hãy đăng nhập để yêu cầu gửi lại email xác minh, hoặc{" "}
              <Link href="/register" className="font-bold text-blue-600">đăng ký lại</Link>.
            </p>
            <Link href="/login" className="mt-6 inline-block rounded-lg bg-slate-900 px-6 py-3 text-sm font-bold text-white">Đến trang đăng nhập</Link>
          </>
        )}
      </section>
    </main>
  );
}
