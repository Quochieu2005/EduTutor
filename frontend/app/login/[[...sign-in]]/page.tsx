import { safeInternalPath } from "@/lib/safe-url";
import { ClerkCombinedSignIn } from "@/components/auth/ClerkCombinedSignIn";


export default async function LoginPage({ searchParams }: { searchParams: Promise<{ returnTo?: string }> }) {
  const { returnTo } = await searchParams;
  const destination = safeInternalPath(returnTo);
  return <ClerkCombinedSignIn returnTo={destination} />;
}
