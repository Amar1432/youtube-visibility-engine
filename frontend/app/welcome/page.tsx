import Link from "next/link";
import { ArrowDown, ArrowRight, Check, Eye, MessageSquareText, Radio, ShieldCheck, Sparkles, Play } from "lucide-react";
import { buttonVariants } from "@/components/ui";

const steps = [
  { icon: Radio, title: "Follow the conversation", copy: "Choose the channels that matter to you. New uploads appear in your workspace as they’re detected." },
  { icon: Sparkles, title: "Find your words", copy: "Get context-aware comment suggestions, with different tones to help you find the right approach." },
  { icon: Eye, title: "Make it yours", copy: "Review, edit, regenerate or reject each draft. You decide what is worth saying." },
];

export default function WelcomePage() {
  return (
    <div className="min-h-screen bg-[#f8f7f4] text-[#20211f]">
      <header className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-5 py-5 sm:px-8 lg:px-12">
        <Link href="/welcome" className="flex items-center gap-2.5 font-semibold tracking-tight" aria-label="Visibility Engine home">
          <span className="flex size-8 items-center justify-center rounded-lg bg-[#d6372b] text-white"><Play size={18} /></span>
          <span>Visibility Engine</span>
        </Link>
        <nav className="flex items-center gap-4 sm:gap-7" aria-label="Main navigation">
          <a href="#how-it-works" className="hidden text-[13px] font-medium text-[#5f625c] transition-colors hover:text-[#20211f] sm:block">How it works</a>
          <Link href="/" className={`${buttonVariants({ variant: "outline", size: "default" })} !border-[#deded8] !bg-white !text-[#20211f] hover:!bg-[#f0efe9]`}>Sign in <ArrowRight size={14} /></Link>
        </nav>
      </header>

      <main>
        <section className="mx-auto grid max-w-7xl gap-12 px-5 pb-20 pt-16 sm:px-8 sm:pt-24 lg:grid-cols-[1fr_1fr] lg:items-center lg:gap-16 lg:px-12 lg:pb-28 lg:pt-28">
          <div className="max-w-2xl">
            <div className="mb-7 inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.13em] text-[#a7362d]"><span className="h-px w-7 bg-[#d6372b]" />A more thoughtful way to engage</div>
            <h1 className="max-w-[11ch] text-[clamp(3rem,7vw,6.2rem)] font-semibold leading-[0.98] tracking-[-0.065em]">Be part of the <span className="text-[#d6372b]">conversation.</span></h1>
            <p className="mt-7 max-w-md text-base leading-7 text-[#62655f] sm:text-lg">Follow the channels you care about, discover new videos, and create comments worth sharing. All in one calm workspace.</p>
            <div className="mt-9 flex flex-wrap items-center gap-5">
              <Link href="/" className={`${buttonVariants({ size: "lg" })} !bg-[#20211f] !text-white hover:!bg-[#42443e]`}>Open your workspace <ArrowRight size={16} /></Link>
              <a href="#how-it-works" className="inline-flex items-center gap-2 text-[13px] font-semibold text-[#4c5049] hover:text-[#d6372b]">Explore how it works <ArrowDown size={14} /></a>
            </div>
            <p className="mt-5 flex items-center gap-2 text-xs text-[#74776f]"><ShieldCheck size={15} /> You review every comment before it’s published.</p>
          </div>

          <div className="relative mx-auto w-full max-w-[590px]" aria-label="Illustration of the review workflow">
            <div className="absolute -inset-4 -rotate-2 rounded-[2rem] bg-[#e9e6dd] sm:-inset-7" />
            <div className="relative overflow-hidden rounded-2xl border border-[#deded7] bg-white shadow-[0_25px_70px_-28px_rgba(35,35,30,0.24)]">
              <div className="flex items-center justify-between border-b border-[#eeeee9] px-5 py-4 sm:px-7"><div className="flex items-center gap-2 text-xs font-semibold"><span className="flex size-7 items-center justify-center rounded-md bg-[#d6372b] text-white"><Play size={15} /></span> Visibility Engine</div><span className="text-xs text-[#85877f]">Review queue</span></div>
              <div className="space-y-4 p-5 sm:p-7">
                <div className="flex items-center gap-3"><div className="flex size-11 shrink-0 items-center justify-center rounded-lg bg-[#f6ece8] text-[#c54a3c]"><Play size={20} /></div><div><p className="text-xs text-[#888a83]">New video detected</p><p className="mt-1 text-sm font-semibold">A new conversation to join</p></div></div>
                <div className="rounded-xl border border-[#e8e8e2] bg-[#fafaf8] p-4 sm:p-5"><div className="flex flex-wrap items-center justify-between gap-3"><span className="flex items-center gap-1.5 text-xs font-semibold text-[#777a73]"><Sparkles size={14} /> Suggested draft</span><span className="rounded-full bg-[#eaf2e8] px-2.5 py-1 text-[11px] font-medium text-[#526e4f]">Ready for review</span></div><p className="mt-4 text-[15px] leading-6 text-[#40433d]">“Really appreciate how you broke this down. The point about staying consistent especially resonated with me.”</p><div className="mt-5 flex items-center gap-2 border-t border-[#e9e9e3] pt-4"><span className="rounded-md bg-[#20211f] px-3 py-1.5 text-xs font-medium text-white">Review draft</span><span className="rounded-md border border-[#deded8] px-3 py-1.5 text-xs font-medium text-[#5e615a]">Edit</span></div></div>
                <div className="flex items-center gap-2 text-xs text-[#85877f]"><Check size={14} className="text-[#6c8969]" /> Your voice. Your decision.</div>
              </div>
            </div>
          </div>
        </section>

        <section id="how-it-works" className="border-y border-[#e3e2dc] bg-[#f0efe9]">
          <div className="mx-auto grid max-w-7xl gap-12 px-5 py-20 sm:px-8 lg:grid-cols-[0.8fr_1.2fr] lg:gap-24 lg:px-12 lg:py-28">
            <div><p className="text-xs font-semibold uppercase tracking-[0.13em] text-[#a7362d]">How it works</p><h2 className="mt-5 max-w-md text-4xl font-semibold leading-[1.08] tracking-[-0.045em] sm:text-5xl">More attention on what matters.</h2><p className="mt-5 max-w-sm text-base leading-7 text-[#686b63]">From a new upload to a considered response, keep the whole process in view.</p></div>
            <div className="divide-y divide-[#dcded5]">{steps.map(({ icon: Icon, title, copy }) => <div key={title} className="grid grid-cols-[40px_1fr] gap-4 py-6 first:pt-0 last:pb-0"><div className="flex size-10 items-center justify-center rounded-lg border border-[#ddded6] bg-[#f8f7f4] text-[#a7362d]"><Icon size={18} /></div><div><h3 className="text-base font-semibold tracking-tight">{title}</h3><p className="mt-2 max-w-md text-sm leading-6 text-[#696c64]">{copy}</p></div></div>)}</div>
          </div>
        </section>

        <section className="mx-auto flex max-w-7xl flex-col gap-8 px-5 py-20 sm:px-8 lg:flex-row lg:items-end lg:justify-between lg:px-12 lg:py-28"><div className="max-w-2xl"><MessageSquareText className="mb-5 text-[#d6372b]" size={24} /><h2 className="text-4xl font-semibold tracking-[-0.045em] sm:text-5xl">Good conversations start with you.</h2><p className="mt-4 max-w-lg text-base leading-7 text-[#686b63]">Monitoring and drafting work without a YouTube connection. Publishing requires a separate confirmation from you.</p></div><Link href="/" className={`${buttonVariants({ size: "lg" })} !bg-[#20211f] !text-white hover:!bg-[#42443e]`}>Open your workspace <ArrowRight size={16} /></Link></section>
      </main>
      <footer className="border-t border-[#e3e2dc]"><div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-5 py-6 text-xs text-[#777a72] sm:px-8 lg:px-12"><span>Visibility Engine</span><Link href="/privacy" className="hover:text-[#20211f]">Privacy policy</Link></div></footer>
    </div>
  );
}
