import { redirect } from "next/navigation";

// Lessons are managed inside the profile; keep old bookmarks working.
export default function LessonsPage() {
  redirect("/profile");
}
