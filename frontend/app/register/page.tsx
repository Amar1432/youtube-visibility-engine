import Link from "next/link";
import { AccountEmailForm } from "@/components/account-email-form";
import { AccountFrame } from "@/components/account-frame";

export default function RegisterPage() {
  return (
    <AccountFrame
      title="Create your workspace"
      description="Verify your email address to choose a password and start following channels."
    >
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
