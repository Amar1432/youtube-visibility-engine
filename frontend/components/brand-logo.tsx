import Image from "next/image";
import Link from "next/link";
import { cn } from "@/lib/utils";

export function BrandLogo({
  href = "/",
  label = "Visibility Engine",
  size = 24,
  className,
  onClick,
}: {
  href?: string;
  label?: string;
  size?: number;
  className?: string;
  onClick?: () => void;
}) {
  return (
    <Link
      href={href}
      onClick={onClick}
      aria-label={label}
      className={cn(
        "inline-flex w-fit items-center gap-2 rounded-md text-[15px] font-semibold tracking-tight transition-opacity hover:opacity-85 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
        className,
      )}
    >
      <Image
        src="/logo.webp"
        alt=""
        width={size}
        height={size}
        unoptimized
        className="shrink-0"
      />
      <span>{label}</span>
    </Link>
  );
}
