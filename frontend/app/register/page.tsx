import Link from "next/link";
import { AccountEmailForm } from "@/components/account-email-form";
import { AccountFrame } from "@/components/account-frame";

export default function RegisterPage() {
  return (
    <AccountFrame
      title="Create your workspace"
      description="Verify your email address to choose a password and start following channels."
    >
      <a href="/api/auth/google/start" className="mb-4 flex w-full justify-center rounded-md border border-border px-4 py-2 text-sm font-medium hover:bg-surface-muted">Continue with Google</a>
      <AccountEmailForm purpose="register" fullWidthButton />
      <p className="mt-5 text-[13px] text-muted">
        Already have an account?{" "}
        <Link href="/" className="font-medium text-foreground underline underline-offset-4">
          Sign in
        </Link>
      </p>
    </AccountFrame>
  );
}
