import Link from "next/link";
import { AccountEmailForm } from "@/components/account-email-form";
import { AccountFrame } from "@/components/account-frame";

export default function ForgotPasswordPage() {
  return (
    <AccountFrame title="Reset your password" description="Enter the verified email address on your account.">
      <AccountEmailForm purpose="reset" />
      <Link href="/" className="mt-5 inline-block text-sm underline underline-offset-4">Back to sign in</Link>
    </AccountFrame>
  );
}
