"use client";

import { EyeInvisibleOutlined, EyeOutlined } from "@ant-design/icons";
import Link from "@/components/AppLink";
import { FormEvent, useState } from "react";
import { register, resendVerificationEmail, type RegisterResult } from "@/lib/api";
import { SocialLoginButtons } from "./SocialLoginButtons";

function authError(error: unknown) {
  const data = (error as { response?: { data?: Record<string, unknown> } })?.response?.data;
  if (typeof data?.detail === "string") return data.detail;
  if (data) {
    const value = Object.values(data).find((item) => typeof item === "string" || Array.isArray(item));
    if (typeof value === "string") return value;
    if (Array.isArray(value) && typeof value[0] === "string") return value[0];
  }
  const errors = (error as { errors?: Array<{ longMessage?: string; message?: string }> })?.errors;
  return errors?.[0]?.longMessage || errors?.[0]?.message || "Không thể đăng ký. Vui lòng thử lại.";
}

export function ApiCombinedSignUp({ returnTo }: { returnTo: string }) {
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [registered, setRegistered] = useState<RegisterResult | null>(null);
  const [notice, setNotice] = useState("");

  async function resend() {
    if (!registered) return;
    setLoading(true);
    setNotice("");
    try {
      setNotice(await resendVerificationEmail(registered.email));
    } catch (reason) {
      setNotice(authError(reason));
    } finally {
      setLoading(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    if (password !== confirmPassword) {
      setError("Mật khẩu xác nhận không khớp.");
      return;
    }
    setLoading(true);
    try {
      setRegistered(await register({ fullName: fullName.trim(), email: email.trim(), password }));
    } catch (reason) {
      setError(authError(reason));
    } finally {
      setLoading(false);
    }
  }

  if (registered) {
    return <main className="grid min-h-screen place-items-center bg-slate-50 px-4 py-10 text-slate-900">
      <section className="w-full max-w-[500px] rounded-2xl border border-slate-200 bg-white p-8 text-center shadow-xl shadow-slate-200/80 sm:p-12">
        <h1 className="text-2xl font-bold">Kiểm tra email của bạn</h1>
        <p className="mt-3 text-sm text-slate-600">{registered.message}</p>
        <p className="mt-2 text-sm font-semibold text-slate-800">{registered.email}</p>
        <p className="mt-2 text-xs text-slate-500">Hãy kiểm tra cả thư rác. Bạn chỉ đăng nhập được sau khi xác minh email.</p>
        {notice && <p role="status" className="mt-4 rounded-lg border border-blue-100 bg-blue-50 px-3 py-2 text-sm text-blue-800">{notice}</p>}
        <button type="button" disabled={loading} onClick={() => void resend()} className="mt-6 h-11 w-full rounded-lg border border-slate-300 text-sm font-bold text-slate-800 transition hover:bg-slate-50 disabled:opacity-60">{loading ? "Đang gửi..." : "Gửi lại email xác minh"}</button>
        <p className="mt-5 text-sm text-slate-600">Đã xác minh? <Link href={`/login?returnTo=${encodeURIComponent(returnTo)}`} className="font-bold text-blue-600">Đăng nhập</Link></p>
      </section>
    </main>;
  }

  const input = "mt-2 h-11 w-full rounded-lg border border-slate-200 bg-white px-4 text-sm outline-none transition focus:border-slate-500 focus:ring-1 focus:ring-slate-300";
  return <main className="grid min-h-screen place-items-center bg-slate-50 px-4 py-10 text-slate-900">
    <section className="w-full max-w-[500px] overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl shadow-slate-200/80">
      <div className="p-8 sm:p-12">
        <header className="mb-8 text-center"><h1 className="text-2xl font-bold">Tạo tài khoản EduTutor</h1><p className="mt-2 text-sm text-slate-500">Đăng ký tài khoản để bắt đầu.</p></header>
        <SocialLoginButtons returnTo={returnTo} />
        <form onSubmit={submit} className="space-y-4">
          <label className="block text-sm font-semibold">Họ và tên<input required value={fullName} onChange={(event) => setFullName(event.target.value)} className={input} placeholder="Nhập họ và tên" /></label>
          <label className="block text-sm font-semibold">Email<input required type="email" autoComplete="email" value={email} onChange={(event) => setEmail(event.target.value)} className={input} placeholder="Nhập địa chỉ email" /></label>
          <label className="block text-sm font-semibold">Mật khẩu<div className="relative"><input required minLength={8} type={showPassword ? "text" : "password"} autoComplete="new-password" value={password} onChange={(event) => setPassword(event.target.value)} className={`${input} pr-12`} placeholder="Tạo mật khẩu" /><button type="button" aria-label="Hiện hoặc ẩn mật khẩu" onClick={() => setShowPassword((value) => !value)} className="absolute bottom-0 right-0 grid h-11 w-11 place-items-center text-slate-400">{showPassword ? <EyeInvisibleOutlined /> : <EyeOutlined />}</button></div></label>
          <label className="block text-sm font-semibold">Xác nhận mật khẩu<div className="relative"><input required minLength={8} type={showConfirmPassword ? "text" : "password"} autoComplete="new-password" value={confirmPassword} onChange={(event) => setConfirmPassword(event.target.value)} className={`${input} pr-12`} placeholder="Nhập lại mật khẩu" /><button type="button" aria-label="Hiện hoặc ẩn mật khẩu xác nhận" onClick={() => setShowConfirmPassword((value) => !value)} className="absolute bottom-0 right-0 grid h-11 w-11 place-items-center text-slate-400">{showConfirmPassword ? <EyeInvisibleOutlined /> : <EyeOutlined />}</button></div></label>
          {error && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">{error}</p>}
          <button disabled={loading} className="h-12 w-full rounded-lg bg-slate-900 text-sm font-bold text-white shadow-md transition hover:bg-slate-800 disabled:opacity-60">{loading ? "Đang đăng ký..." : "Đăng ký"}</button>
        </form>
      </div>
      <footer className="border-t border-slate-200 bg-slate-50 px-6 py-5 text-center text-sm text-slate-600">Đã có tài khoản? <Link href="/login" className="font-bold text-blue-600">Đăng nhập</Link></footer>
    </section>
  </main>;
}
