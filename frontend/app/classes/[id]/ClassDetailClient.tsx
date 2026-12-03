"use client";

import { useState, useEffect } from "react";
import Link from "@/components/AppLink";
import { useEduUser, useEduClerk } from "@/lib/auth";

import { Header } from "@/components/Header";
import { Footer } from "@/components/Footer";
import { edututorApi } from "@/lib/edututor-api";
import { toast } from "@/lib/toast";
import { useLiveApiRevision } from "@/lib/use-live-api-revision";
import type { ClassListing } from "@/lib/presentation-models";

interface ClassDetailClientProps {
  initialClass: ClassListing;
}

export function ClassDetailClient({ initialClass }: ClassDetailClientProps) {
  const apiRevision = useLiveApiRevision();
  const { isSignedIn, user } = useEduUser();
  const { openSignIn } = useEduClerk();
  const actorType = user?.publicMetadata.role ?? null;

  // Keep API-driven class details live when the parent refreshes its snapshot.
  // Storing the initial prop in state permanently made later API responses
  // invisible until a full page reload.
  const classItem = initialClass;
  const [isApplied, setIsApplied] = useState(false);
  const [isApplying, setIsApplying] = useState(false);
  const [applyNotification, setApplyNotification] = useState<string | null>(null);
  const [isApplyModalOpen, setIsApplyModalOpen] = useState(false);
  const [applyNote, setApplyNote] = useState("");

  useEffect(() => {
    if (actorType !== "tutor") {
      return;
    }
    let isCurrent = true;
    edututorApi.myTutorJobApplications()
      .then((applications) => {
        if (isCurrent) setIsApplied(applications.some((application) => application.job_slug === classItem.id));
      })
      .catch(() => undefined);
    return () => { isCurrent = false; };
  }, [actorType, apiRevision, classItem.id]);

  // Luồng gia sư nhận lớp (dành cho lớp needing)
  const handleApply = async () => {
    if (classItem.postedByType === "admin") return;
    if (!isSignedIn) {
      openSignIn({
        fallbackRedirectUrl: typeof window !== "undefined" ? window.location.href : undefined,
      });
      return;
    }
    if (actorType !== "tutor") {
      toast.info("Chỉ gia sư đã được cấp tài khoản mới có thể đề nghị dạy lớp này.");
      return;
    }
    setApplyNotification(null);
    setApplyNote("");
    setIsApplyModalOpen(true);
  };

  const handleConfirmApply = async (event: React.FormEvent) => {
    event.preventDefault();
    setIsApplying(true);
    setApplyNotification(null);
    try {
      const result = await edututorApi.applyForTutorJob(classItem.id, {
        cover_letter: applyNote.trim() || undefined,
      });
      setIsApplied(true);
      setIsApplyModalOpen(false);
      setApplyNotification(result.message || "Đã gửi đề nghị nhận lớp thành công.");
      toast.success("Đã gửi đề nghị nhận lớp thành công.");
    } catch (error) {
      const detail = (error as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      const message = detail || "Không thể gửi đề nghị lúc này. Vui lòng thử lại sau.";
      setApplyNotification(message);
      toast.error(message);
    } finally {
      setIsApplying(false);
    }
  };

  return (
    <div className="min-h-screen flex flex-col bg-gray-50 text-gray-900">
      <Header />

      <main className="min-w-0 flex-1 max-w-5xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-8">
        {/* Breadcrumb */}
        <nav aria-label="Breadcrumb" className="text-xs text-gray-500">
          <ol className="flex items-center gap-1.5 flex-wrap">
            <li>
              <Link href="/" className="hover:text-blue-600 transition-colors">
                Trang chủ
              </Link>
            </li>
            <li>/</li>
            <li>
              <Link href="/classes" className="hover:text-blue-600 transition-colors">
                Lớp học
              </Link>
            </li>
            <li>/</li>
            <li>
              <Link
                href={`/classes?category=${classItem.category}`}
                className="hover:text-blue-600 transition-colors"
              >
                {classItem.categoryName}
              </Link>
            </li>
            <li>/</li>
            <li className="font-semibold text-gray-900">{classItem.code}</li>
          </ol>
        </nav>

        {/* Thông báo đăng ký nhận lớp thành công (Gia sư) */}
        {applyNotification && (
          <div
            role="status"
            className="p-4 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm font-medium flex items-center justify-between shadow-xs animate-in fade-in"
          >
            <div className="flex items-center gap-2.5">
              <svg className="w-5 h-5 text-emerald-600 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
              </svg>
              <span>{applyNotification}</span>
            </div>
            <button
              type="button"
              onClick={() => setApplyNotification(null)}
              className="text-emerald-700 hover:text-emerald-900 font-bold p-1 cursor-pointer"
              aria-label="Đóng thông báo"
            >
              ✕
            </button>
          </div>
        )}

        {isApplyModalOpen && (
          <div
            className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-xs"
            role="dialog"
            aria-modal="true"
            aria-labelledby="class-application-title"
            onClick={(event) => {
              if (event.target === event.currentTarget && !isApplying) setIsApplyModalOpen(false);
            }}
          >
            <form onSubmit={handleConfirmApply} className="w-full max-w-lg overflow-hidden rounded-3xl border border-blue-100 bg-white shadow-2xl">
              <div className="flex items-start justify-between gap-4 border-b border-slate-100 bg-slate-50 px-6 py-5">
                <div>
                  <h2 id="class-application-title" className="text-lg font-extrabold text-slate-900">Đề nghị dạy lớp này</h2>
                  <p className="mt-1 text-xs text-slate-500">{classItem.code} · {classItem.subject} · {classItem.grade}</p>
                </div>
                <button type="button" disabled={isApplying} onClick={() => setIsApplyModalOpen(false)} className="grid h-9 w-9 place-items-center rounded-xl border border-slate-200 text-slate-500 hover:bg-white" aria-label="Đóng">×</button>
              </div>
              <div className="space-y-4 p-6">
                <div className="rounded-2xl border border-blue-100 bg-blue-50 p-4 text-xs leading-5 text-slate-700">
                  <p><strong>Lớp:</strong> {classItem.title}</p>
                  <p><strong>Lịch dự kiến:</strong> {classItem.schedule}</p>
                  <p><strong>Học phí:</strong> {classItem.fee}</p>
                </div>
                <label className="block text-sm font-bold text-slate-800">
                  Lời nhắn tới học viên/phụ huynh
                  <textarea
                    value={applyNote}
                    onChange={(event) => setApplyNote(event.target.value)}
                    maxLength={3000}
                    rows={4}
                    placeholder="Giới thiệu kinh nghiệm, thời gian có thể bắt đầu và lý do bạn phù hợp với lớp..."
                    className="mt-2 w-full resize-none rounded-xl border border-slate-200 px-3 py-2 text-sm font-normal outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
                  />
                </label>
                <p className="text-xs text-slate-500">Đề nghị sẽ được lưu trên hệ thống và gửi tới Admin để theo dõi.</p>
                <div className="flex justify-end gap-3 border-t border-slate-100 pt-4">
                  <button type="button" disabled={isApplying} onClick={() => setIsApplyModalOpen(false)} className="rounded-xl border border-slate-200 px-4 py-2.5 text-xs font-bold text-slate-600 hover:bg-slate-50">Hủy</button>
                  <button type="submit" disabled={isApplying} className="rounded-xl bg-blue-600 px-5 py-2.5 text-xs font-bold text-white hover:bg-blue-700 disabled:cursor-wait disabled:opacity-60">
                    {isApplying ? "Đang gửi đề nghị..." : "Xác nhận đề nghị dạy"}
                  </button>
                </div>
              </div>
            </form>
          </div>
        )}

        {/* 9. THÔNG TIN CHI TIẾT LỚP HỌC */}
        <article className="min-w-0 overflow-hidden bg-white rounded-2xl p-6 sm:p-8 shadow-xs border border-gray-200 space-y-6">
          {/* Header chi tiết: Mã lớp, Trạng thái, Tiêu đề */}
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 pb-6 border-b border-gray-100">
            <div className="space-y-1.5">
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-xs font-bold px-2.5 py-1 rounded-md bg-blue-100 text-blue-800">
                  Mã lớp: {classItem.code}
                </span>
                <span className="text-xs font-semibold px-2.5 py-1 rounded-md bg-purple-100 text-purple-800">
                  {classItem.categoryName}
                </span>
                {classItem.status === "needing" ? (
                  <span className="text-xs font-semibold px-2.5 py-1 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 flex items-center gap-1">
                    <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse"></span>
                    Đang cần tuyển gia sư
                  </span>
                ) : (
                  <span className="text-xs font-semibold px-2.5 py-1 rounded-full bg-indigo-50 text-indigo-700 border border-indigo-200">
                    ✓ Đã có gia sư nhận lớp
                  </span>
                )}
              </div>
              <h1 className="text-2xl sm:text-3xl font-bold text-gray-900 leading-tight">
                {classItem.title}
              </h1>
              <p className="text-xs text-gray-500 flex items-center gap-1">
                <svg className="w-4 h-4 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z" />
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M15 11a3 3 0 11-6 0 3 3 0 016 0z" />
                </svg>
                <span>{classItem.address}</span>
              </p>
            </div>

            {/* Khối học phí + Trạng thái tuyển sinh */}
            <div className="sm:text-right shrink-0">
              <span className="text-xs text-gray-400 block uppercase">Mức học phí / lương</span>
              <span className="text-2xl font-black text-transparent bg-clip-text bg-gradient-to-r from-blue-600 to-purple-600">
                {classItem.fee}
              </span>
              {classItem.status === "needing" && classItem.postedByType !== "admin" && actorType === "tutor" ? (
                <div className="mt-2">
                  <button
                    type="button"
                    disabled={isApplied || isApplying}
                    onClick={handleApply}
                    className={`px-5 py-2.5 rounded-xl text-xs font-bold transition-all shadow-xs ${
                      isApplied
                        ? "bg-emerald-100 text-emerald-800 cursor-default"
                        : "bg-gradient-to-r from-blue-600 to-purple-600 hover:from-blue-700 hover:to-purple-700 text-white active:scale-98 cursor-pointer"
                    }`}
                  >
                    {isApplied ? "✓ Đã gửi đề nghị" : isApplying ? "Đang gửi..." : "Đề nghị dạy lớp này"}
                  </button>
                </div>
              ) : classItem.status === "needing" && classItem.postedByType !== "admin" ? (
                <p className="mt-2 text-xs font-semibold text-slate-500">Chỉ gia sư được cấp tài khoản mới có thể đề nghị dạy lớp này.</p>
              ) : classItem.postedByType === "admin" ? (
                <p className="mt-2 text-xs font-semibold text-slate-500">Tin tuyển dụng do Admin đăng · xem thông tin tại trang Tuyển dụng</p>
              ) : (
                <p className="mt-2 text-xs font-semibold text-slate-500">Lớp đã đóng nhận đề nghị.</p>
              )}
            </div>
          </div>

          {/* Bảng thuộc tính chi tiết */}
          <div className="grid min-w-0 grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-4 p-4 rounded-xl bg-gray-50 border border-gray-100 text-xs">
            <div className="min-w-0">
              <span className="text-gray-400 block">Môn học & Khối:</span>
              <span className="font-bold text-gray-900 text-sm">{classItem.subject} – {classItem.grade}</span>
            </div>
            <div className="min-w-0">
              <span className="text-gray-400 block">Hình thức học:</span>
              <span className="font-semibold text-purple-700 text-sm capitalize">
                {classItem.teachingMode === "online" ? "Online" : classItem.teachingMode === "both" ? "Online & Trực tiếp" : "Trực tiếp tại nhà"}
              </span>
            </div>
            <div className="min-w-0">
              <span className="text-gray-400 block">Thời gian học:</span>
              <span className="font-semibold text-gray-900 text-sm whitespace-pre-wrap break-words [overflow-wrap:anywhere]">{classItem.schedule}</span>
            </div>
            <div>
              <span className="text-gray-400 block">Số buổi mỗi tuần:</span>
              <span className="font-semibold text-gray-900 text-sm">{classItem.sessionsPerWeek} buổi / tuần</span>
            </div>
            <div>
              <span className="text-gray-400 block">Thời lượng buổi học:</span>
              <span className="font-semibold text-gray-900 text-sm">{classItem.sessionDuration}</span>
            </div>
            <div>
              <span className="text-gray-400 block">Thông tin liên hệ:</span>
              <span className="font-semibold text-blue-600 text-sm">{classItem.contact}</span>
            </div>
          </div>

          {/* Mô tả chi tiết */}
          <div className="min-w-0 space-y-2">
            <h2 className="text-base font-bold text-gray-900">Mô tả chi tiết lớp học</h2>
            <p className="min-w-0 whitespace-pre-wrap break-words [overflow-wrap:anywhere] text-sm text-gray-700 leading-relaxed bg-white p-4 rounded-xl border border-gray-100">
              {classItem.description}
            </p>
          </div>

          {/* Yêu cầu đối với gia sư */}
          <div className="min-w-0 space-y-2">
            <h2 className="text-base font-bold text-gray-900">Yêu cầu đối với gia sư</h2>
            <div className="min-w-0 whitespace-pre-wrap break-words [overflow-wrap:anywhere] p-4 rounded-xl bg-blue-50/60 border border-blue-100 text-sm text-blue-900 leading-relaxed">
              {classItem.requirements}
            </div>
          </div>

        </article>

      </main>

      <Footer />
    </div>
  );
}
