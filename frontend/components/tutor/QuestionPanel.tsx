"use client";

import { useCallback, useState } from "react";
import { edututorApi, type TutorQuestion } from "@/lib/edututor-api";
import { toast } from "@/lib/toast";
import { Empty, fieldClassName, formatDate, PanelHeading, Pending, useLoad } from "@/components/account/shared";

function Question({ question, onSaved }: { question: TutorQuestion; onSaved: () => void }) {
  const [editing, setEditing] = useState(!question.answer);
  const [answer, setAnswer] = useState(question.answer ?? "");
  const [saving, setSaving] = useState(false);

  const send = async (event: React.FormEvent) => {
    event.preventDefault();
    setSaving(true);
    try {
      await edututorApi.answerTutorQuestion(question.id, { answer: answer.trim() });
      setEditing(false);
      toast.success("Đã đăng câu trả lời lên hồ sơ của bạn.");
      onSaved();
    } catch {
      // The shared API toast already explains why.
    } finally {
      setSaving(false);
    }
  };

  return <li className="rounded-xl border border-slate-200 p-4">
    <p className="text-xs text-slate-500">{question.student}{question.created_at ? ` · ${formatDate(question.created_at)}` : ""}</p>
    <p className="mt-1 whitespace-pre-line break-words font-semibold text-slate-900">{question.content}</p>
    {editing ? <form onSubmit={send} className="mt-3 space-y-2">
      <textarea required minLength={3} maxLength={3000} rows={3} aria-label={`Trả lời ${question.student}`} value={answer} onChange={(event) => setAnswer(event.target.value)} className={`${fieldClassName} py-2`} placeholder="Câu trả lời sẽ hiển thị công khai trên hồ sơ của bạn" />
      <div className="flex justify-end"><button disabled={saving} className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-bold text-white hover:bg-blue-700 disabled:opacity-60">{saving ? "Đang gửi..." : "Trả lời"}</button></div>
    </form> : <div className="mt-3 rounded-lg bg-blue-50 p-3 text-sm text-blue-900">
      <p className="whitespace-pre-line break-words">{question.answer}</p>
      <button type="button" onClick={() => setEditing(true)} className="mt-2 text-xs font-bold text-blue-600">Sửa câu trả lời</button>
    </div>}
  </li>;
}

export function QuestionPanel() {
  const load = useCallback(() => edututorApi.tutorQuestionInbox(), []);
  const { data, error, reload } = useLoad(load);

  return <div className="space-y-4">
    <PanelHeading title="Câu hỏi" text="Câu hỏi phụ huynh và học viên gửi trên hồ sơ công khai của bạn." />
    {!data ? <Pending error={error} onRetry={reload} /> : data.length === 0 ? <Empty>Chưa có câu hỏi nào.</Empty> : <ul className="space-y-3">{data.map((question) => <Question key={question.id} question={question} onSaved={reload} />)}</ul>}
  </div>;
}
