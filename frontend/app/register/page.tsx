import Link from "next/link";
import { AccountEmailForm } from "@/components/account-email-form";
import { AccountFrame } from "@/components/account-frame";

export default function RegisterPage() {
  return (
    <AccountFrame
      title="Create your workspace"
      description="Verify your email address to choose a password and start following channels."
    >
      <AccountEmailForm purpose="register" />
      <p className="mt-5 text-sm text-muted">
        Already have an account? <Link href="/" className="text-foreground underline underline-offset-4">Sign in</Link>
      </p>
    </AccountFrame>
  );
}
