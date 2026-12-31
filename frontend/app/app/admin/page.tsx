import { apiFetch } from "@/lib/api";
import { EmptyState } from "@/components/ui";
import AdminClient, { type ApiKeyRow, type ApprovalRow, type AuditRow, type OrgInfo, type SessionRow, type UsageInfo, type UserRow } from "@/components/AdminClient";

export default async function AdminPage() {
  let org: OrgInfo;
  let keys: ApiKeyRow[] = [];
  let usage: UsageInfo;
  let audit: AuditRow[] = [];
  try {
    [org, usage] = await Promise.all([
      apiFetch<OrgInfo>("/api/v1/org"),
      apiFetch<UsageInfo>("/api/v1/usage?days=30"),
    ]);
  } catch (e) {
    return <EmptyState title="Could not load administration" hint={(e as { message?: string }).message} />;
  }
  try {
    keys = await apiFetch<ApiKeyRow[]>("/api/v1/auth/keys");
  } catch { /* non-admin roles cannot list keys */ }
  try {
    audit = await apiFetch<AuditRow[]>("/api/v1/audit?limit=30");
  } catch { /* non-admin roles cannot read audit */ }
  let approvals: ApprovalRow[] = [];
  try {
    approvals = await apiFetch<ApprovalRow[]>("/api/v1/approvals?status=pending");
  } catch { /* non-admin roles cannot list approvals */ }
  let users: UserRow[] = [];
  try {
    users = await apiFetch<UserRow[]>("/api/v1/users");
  } catch { /* non-admin roles cannot list users */ }
  let sessions: SessionRow[] = [];
  try {
    sessions = await apiFetch<SessionRow[]>("/api/v1/auth/sessions");
  } catch { /* non-admin roles cannot list sessions */ }

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-xl font-bold tracking-tight">Administration</h1>
        <p className="mt-1 text-sm text-ink-dim">
          Organisation settings, API-key lifecycle, usage metering, retention, approvals and the hash-chained audit trail.
        </p>
      </header>
      <AdminClient org={org} keys={keys} usage={usage} audit={audit} approvals={approvals} users={users} sessions={sessions} />
    </div>
  );
}
