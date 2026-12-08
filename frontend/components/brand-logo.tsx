import Image from "next/image";
import Link from "next/link";
import { cn } from "@/lib/utils";

export function BrandLogo({
  href = "/",
  label = "Visibility Engine",
  variant = "logo",
  size = 24,
  className,
  onClick,
}: {
  href?: string;
  label?: string;
  variant?: "logo" | "banner";
  size?: number;
  className?: string;
  onClick?: () => void;
}) {
  if (variant === "banner") {
    const bannerWidth = Math.round((560 / 96) * size);
    return (
      <Link
        href={href}
        onClick={onClick}
        aria-label={label}
        className={cn(
          "inline-flex w-fit items-center rounded-md transition-opacity hover:opacity-85 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
          className,
        )}
      >
        <Image
          src="/banner.webp"
          alt=""
          width={bannerWidth}
          height={size}
          unoptimized
          style={{ height: size, width: "auto" }}
          className="brand-banner-dark shrink-0"
        />
        <Image
          src="/banner-light.webp"
          alt=""
          width={bannerWidth}
          height={size}
          unoptimized
          style={{ height: size, width: "auto" }}
          className="brand-banner-light shrink-0"
        />
      </Link>
    );
  }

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
