import Link from "@/components/AppLink";

export default function NotFound() {
  return <main className="grid min-h-screen place-items-center bg-slate-50 px-4 text-center text-slate-900">
    <div>
      <p className="text-6xl font-black text-blue-600">404</p>
      <h1 className="mt-3 text-2xl font-bold">Không tìm thấy trang</h1>
      <p className="mt-2 text-sm text-slate-500">Trang bạn đang tìm không tồn tại hoặc đã bị gỡ.</p>
      <Link href="/" className="mt-6 inline-flex rounded-xl bg-blue-600 px-5 py-2.5 text-sm font-bold text-white hover:bg-blue-700">Về trang chủ</Link>
    </div>
  </main>;
}
