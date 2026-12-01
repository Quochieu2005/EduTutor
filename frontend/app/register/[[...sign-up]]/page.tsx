import { safeInternalPath } from "@/lib/safe-url";
import { ApiCombinedSignUp } from "@/components/auth/ApiCombinedSignUp";

export default async function RegisterPage({ searchParams }: { searchParams: Promise<{ redirect_url?: string }> }) {
  const { redirect_url } = await searchParams;
  const returnTo = safeInternalPath(redirect_url);
  return <ApiCombinedSignUp returnTo={returnTo} />;
}
