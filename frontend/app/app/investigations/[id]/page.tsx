import Link from "next/link";

import { apiFetch } from "@/lib/api";
import { EmptyState } from "@/components/ui";
import InvestigationDetailClient, {
  type InvestigationDetail,
  type TimelineItem,
} from "@/components/InvestigationDetailClient";

export default async function InvestigationDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  let detail: InvestigationDetail;
  let timeline: TimelineItem[] = [];
  try {
    detail = await apiFetch<InvestigationDetail>(`/api/v1/investigations/${id}`);
    const tl = await apiFetch<{ timeline: TimelineItem[] }>(`/api/v1/investigations/${id}/timeline`).catch(() => ({ timeline: [] }));
    timeline = tl.timeline;
  } catch (e) {
    return <EmptyState title="Could not load investigation" hint={(e as { message?: string }).message} />;
  }

  return (
    <div className="space-y-5">
      <header>
        <Link href="/app/investigations" className="text-xs text-ink-faint hover:text-ink">← investigations</Link>
        <h1 className="mt-2 text-xl font-bold tracking-tight">{detail.title}</h1>
      </header>
      <InvestigationDetailClient initial={detail} timeline={timeline} />
    </div>
  );
}
