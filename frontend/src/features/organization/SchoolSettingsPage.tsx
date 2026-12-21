import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Building2, Copy, Mail, Plus } from 'lucide-react'
import { toast } from 'sonner'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { ErrorState, LoadingRows, PageHeader, Spinner, ToneBadge } from '@/components/common'
import { api, errorMessage } from '@/lib/api'
import { formatDateTime } from '@/lib/status'
import type { MyOrganization, OrgRole } from '@/lib/types'

/** Roles a school may grant. super_admin is platform authority and is deliberately absent:
 *  the backend refuses it, and offering it here would promise something that cannot happen. */
export const GRANTABLE_ROLES: { value: OrgRole; label: string }[] = [
  { value: 'school_admin', label: 'School administrator' },
  { value: 'principal', label: 'Principal' },
  { value: 'hr_manager', label: 'HR manager' },
  { value: 'interviewer', label: 'Teacher / Interviewer' },
  { value: 'reviewer', label: 'Reviewer' },
]

const ROLE_LABEL: Record<string, string> = Object.fromEntries(GRANTABLE_ROLES.map(r => [r.value, r.label]))

const hexColour = z
  .string()
  .trim()
  .regex(/^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/, 'Use a hex colour such as #14532d')
  .or(z.literal(''))

export const settingsSchema = z.object({
  name: z.string().trim().min(1, 'School name is required').max(200),
  primary_color: hexColour,
  secondary_color: hexColour,
  contact_email: z.string().trim().email('Enter a valid email address').or(z.literal('')),
  contact_phone: z.string().trim().max(64),
  // The platform default is 365 days. Shortening a window DELETES records, so the field
  // is deliberately not pre-filled with a suggestion.
  recording_retention_days: z.coerce.number().int().min(1).max(3650).or(z.literal('')),
  report_retention_days: z.coerce.number().int().min(1).max(3650).or(z.literal('')),
})
type SettingsValues = z.input<typeof settingsSchema>

function SettingsForm({ organization }: { organization: MyOrganization }) {
  const qc = useQueryClient()
  const form = useForm<SettingsValues>({
    resolver: zodResolver(settingsSchema),
    defaultValues: {
      name: organization.name,
      primary_color: organization.primary_color ?? '',
      secondary_color: organization.secondary_color ?? '',
      contact_email: organization.contact_email ?? '',
      contact_phone: organization.contact_phone ?? '',
      recording_retention_days: organization.recording_retention_days ?? '',
      report_retention_days: organization.report_retention_days ?? '',
    },
  })

  const save = useMutation({
    mutationFn: (values: SettingsValues) =>
      api.updateOrganization({
        name: String(values.name),
        primary_color: values.primary_color === '' ? null : String(values.primary_color),
        secondary_color: values.secondary_color === '' ? null : String(values.secondary_color),
        contact_email: values.contact_email === '' ? null : String(values.contact_email),
        contact_phone: values.contact_phone === '' ? null : String(values.contact_phone),
        recording_retention_days: values.recording_retention_days === '' ? null : Number(values.recording_retention_days),
        report_retention_days: values.report_retention_days === '' ? null : Number(values.report_retention_days),
      }),
    onSuccess: () => {
      toast.success('School settings saved')
      qc.invalidateQueries({ queryKey: ['organization'] })
    },
  })

  const e = form.formState.errors
  const primary = form.watch('primary_color')
  const secondary = form.watch('secondary_color')

  return (
    <Card>
      <CardHeader>
        <CardTitle>School details and branding</CardTitle>
        <CardDescription>These appear on generated reports. Branding is specific to this school and never appears on another school's reports.</CardDescription>
      </CardHeader>
      <CardContent>
        <form className="space-y-5" onSubmit={form.handleSubmit(v => save.mutate(v))} noValidate>
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-2 sm:col-span-2">
              <Label htmlFor="org-name">School name</Label>
              <Input id="org-name" {...form.register('name')} aria-invalid={!!e.name} aria-describedby={e.name ? 'org-name-error' : undefined} />
              {e.name && <p id="org-name-error" className="text-sm text-destructive">{e.name.message}</p>}
            </div>

            <div className="space-y-2">
              <Label htmlFor="org-primary">Primary colour</Label>
              <div className="flex items-center gap-2">
                <Input id="org-primary" placeholder="#14532d" {...form.register('primary_color')} aria-invalid={!!e.primary_color} aria-describedby={e.primary_color ? 'org-primary-error' : undefined} />
                <span
                  aria-hidden="true"
                  className="h-9 w-9 shrink-0 rounded border"
                  style={{ background: /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(primary ?? '') ? String(primary) : 'transparent' }}
                />
              </div>
              {e.primary_color && <p id="org-primary-error" className="text-sm text-destructive">{e.primary_color.message}</p>}
            </div>

            <div className="space-y-2">
              <Label htmlFor="org-secondary">Secondary colour</Label>
              <div className="flex items-center gap-2">
                <Input id="org-secondary" placeholder="#d4a017" {...form.register('secondary_color')} aria-invalid={!!e.secondary_color} aria-describedby={e.secondary_color ? 'org-secondary-error' : undefined} />
                <span
                  aria-hidden="true"
                  className="h-9 w-9 shrink-0 rounded border"
                  style={{ background: /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(secondary ?? '') ? String(secondary) : 'transparent' }}
                />
              </div>
              {e.secondary_color && <p id="org-secondary-error" className="text-sm text-destructive">{e.secondary_color.message}</p>}
            </div>

            <div className="space-y-2">
              <Label htmlFor="org-email">Contact email</Label>
              <Input id="org-email" type="email" {...form.register('contact_email')} aria-invalid={!!e.contact_email} aria-describedby={e.contact_email ? 'org-email-error' : undefined} />
              {e.contact_email && <p id="org-email-error" className="text-sm text-destructive">{e.contact_email.message}</p>}
            </div>

            <div className="space-y-2">
              <Label htmlFor="org-phone">Contact phone</Label>
              <Input id="org-phone" {...form.register('contact_phone')} />
            </div>
          </div>

          <div className="space-y-3 rounded-lg border p-4">
            <div>
              <h3 className="font-medium">Retention</h3>
              <p className="text-sm text-muted-foreground">
                Leave blank to use the platform default of 365 days. Shortening a window permanently deletes records
                once automatic deletion is enabled, so set only the windows your school has agreed.
              </p>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-2">
                <Label htmlFor="org-rec-days">Recordings kept for (days)</Label>
                <Input id="org-rec-days" inputMode="numeric" placeholder="365" {...form.register('recording_retention_days')} aria-invalid={!!e.recording_retention_days} />
                {e.recording_retention_days && <p className="text-sm text-destructive">{e.recording_retention_days.message}</p>}
              </div>
              <div className="space-y-2">
                <Label htmlFor="org-rep-days">Reports kept for (days)</Label>
                <Input id="org-rep-days" inputMode="numeric" placeholder="365" {...form.register('report_retention_days')} aria-invalid={!!e.report_retention_days} />
                {e.report_retention_days && <p className="text-sm text-destructive">{e.report_retention_days.message}</p>}
              </div>
            </div>
            <Alert>
              <AlertDescription>
                Automatic deletion is controlled by the platform operator and is currently switched off. Nothing is
                deleted on a schedule until it is enabled. An interview placed under legal hold is never deleted.
              </AlertDescription>
            </Alert>
          </div>

          {save.isError && (
            <Alert variant="destructive">
              <AlertDescription>{errorMessage(save.error)}</AlertDescription>
            </Alert>
          )}

          <Button type="submit" disabled={save.isPending}>
            {save.isPending && <Spinner />}
            Save settings
          </Button>
        </form>
      </CardContent>
    </Card>
  )
}

function BranchesCard({ organization }: { organization: MyOrganization }) {
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [address, setAddress] = useState('')
  const [schoolId, setSchoolId] = useState(organization.schools[0]?.id ?? '')

  const create = useMutation({
    mutationFn: () => api.createBranch({ school_id: schoolId, name: name.trim(), address: address.trim() || null }),
    onSuccess: () => {
      toast.success(`Branch "${name.trim()}" added`)
      qc.invalidateQueries({ queryKey: ['organization'] })
      setName(''); setAddress(''); setOpen(false)
    },
  })

  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-4">
        <div>
          <CardTitle>Branches</CardTitle>
          <CardDescription>Campuses within this school. Staff can be scoped to a single branch.</CardDescription>
        </div>
        <Button size="sm" onClick={() => setOpen(true)} disabled={organization.schools.length === 0}>
          <Plus className="size-4" aria-hidden="true" />
          Add branch
        </Button>
      </CardHeader>
      <CardContent>
        {organization.branches.length === 0 ? (
          <p className="py-6 text-center text-sm text-muted-foreground">No branches yet.</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Branch</TableHead>
                <TableHead>Address</TableHead>
                <TableHead>Status</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {organization.branches.map(branch => (
                <TableRow key={branch.id}>
                  <TableCell className="font-medium">{branch.name}</TableCell>
                  <TableCell className="text-muted-foreground">{branch.address ?? '—'}</TableCell>
                  <TableCell>
                    <ToneBadge tone={branch.is_active ? 'success' : 'neutral'}>{branch.is_active ? 'Active' : 'Inactive'}</ToneBadge>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}

        <Dialog open={open} onOpenChange={setOpen}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>Add a branch</DialogTitle>
              <DialogDescription>A branch is a campus of this school.</DialogDescription>
            </DialogHeader>
            <div className="space-y-4">
              {organization.schools.length > 1 && (
                <div className="space-y-2">
                  <Label htmlFor="branch-school">School</Label>
                  <Select value={schoolId} onValueChange={setSchoolId}>
                    <SelectTrigger id="branch-school"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {organization.schools.map(s => <SelectItem key={s.id} value={s.id}>{s.name}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </div>
              )}
              <div className="space-y-2">
                <Label htmlFor="branch-name">Branch name</Label>
                <Input id="branch-name" value={name} onChange={ev => setName(ev.target.value)} placeholder="Main Campus" />
              </div>
              <div className="space-y-2">
                <Label htmlFor="branch-address">Address (optional)</Label>
                <Input id="branch-address" value={address} onChange={ev => setAddress(ev.target.value)} />
              </div>
              {create.isError && (
                <Alert variant="destructive"><AlertDescription>{errorMessage(create.error)}</AlertDescription></Alert>
              )}
            </div>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
              <Button onClick={() => create.mutate()} disabled={create.isPending || !name.trim() || !schoolId}>
                {create.isPending && <Spinner />}
                Add branch
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </CardContent>
    </Card>
  )
}

function InvitationsCard({ organization }: { organization: MyOrganization }) {
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const [email, setEmail] = useState('')
  const [role, setRole] = useState<OrgRole>('interviewer')
  const [issued, setIssued] = useState<{ email: string; token: string } | null>(null)

  const query = useQuery({ queryKey: ['invitations'], queryFn: api.invitations })

  const invite = useMutation({
    mutationFn: () => api.createInvitation({ email: email.trim().toLowerCase(), role }),
    onSuccess: created => {
      // Held in component state and shown once. The backend stores only a hash, so this
      // is the single moment the token exists in readable form anywhere.
      setIssued({ email: created.email, token: created.token })
      qc.invalidateQueries({ queryKey: ['invitations'] })
      setEmail(''); setOpen(false)
    },
  })

  const revoke = useMutation({
    mutationFn: api.revokeInvitation,
    onSuccess: () => {
      toast.success('Invitation revoked')
      qc.invalidateQueries({ queryKey: ['invitations'] })
    },
  })

  const copy = async (token: string) => {
    try {
      await navigator.clipboard.writeText(token)
      toast.success('Invitation token copied')
    } catch {
      toast.error('Could not copy. Select the token and copy it manually.')
    }
  }

  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-4">
        <div>
          <CardTitle>Staff invitations</CardTitle>
          <CardDescription>Invite someone to join this school in a role. Invitations expire after 7 days.</CardDescription>
        </div>
        <Button size="sm" onClick={() => setOpen(true)}>
          <Mail className="size-4" aria-hidden="true" />
          Invite staff
        </Button>
      </CardHeader>
      <CardContent className="space-y-4">
        {issued && (
          <Alert>
            <AlertTitle>Invitation for {issued.email}</AlertTitle>
            <AlertDescription className="space-y-2">
              <p>
                Send this token to {issued.email} by a separate, trusted channel. It is a credential: anyone holding it
                can create an account in this school. <strong>It is shown once and cannot be retrieved again.</strong>
              </p>
              <div className="flex items-center gap-2">
                <code className="block w-full overflow-x-auto rounded bg-muted px-2 py-1 text-xs">{issued.token}</code>
                <Button size="sm" variant="outline" onClick={() => copy(issued.token)}>
                  <Copy className="size-4" aria-hidden="true" />
                  Copy
                </Button>
              </div>
              <Button size="sm" variant="ghost" onClick={() => setIssued(null)}>Dismiss</Button>
            </AlertDescription>
          </Alert>
        )}

        {query.isPending ? (
          <LoadingRows rows={3} />
        ) : query.isError ? (
          <ErrorState error={query.error} onRetry={() => void query.refetch()} />
        ) : query.data.items.length === 0 ? (
          <p className="py-6 text-center text-sm text-muted-foreground">No invitations yet.</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Email</TableHead>
                <TableHead>Role</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Expires</TableHead>
                <TableHead className="sr-only">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {query.data.items.map(inv => (
                <TableRow key={inv.id}>
                  <TableCell className="font-medium">{inv.email}</TableCell>
                  <TableCell>{ROLE_LABEL[inv.role] ?? inv.role}</TableCell>
                  <TableCell>
                    <ToneBadge tone={inv.status === 'accepted' ? 'success' : inv.status === 'pending' ? 'info' : 'neutral'}>
                      {inv.status}
                    </ToneBadge>
                  </TableCell>
                  <TableCell className="text-muted-foreground">{formatDateTime(inv.expires_at)}</TableCell>
                  <TableCell className="text-right">
                    {inv.status === 'pending' && (
                      <Button size="sm" variant="ghost" onClick={() => revoke.mutate(inv.id)} disabled={revoke.isPending}>
                        Revoke
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}

        <Dialog open={open} onOpenChange={setOpen}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>Invite staff</DialogTitle>
              <DialogDescription>They set their own password when they accept.</DialogDescription>
            </DialogHeader>
            <div className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="invite-email">Email</Label>
                <Input id="invite-email" type="email" value={email} onChange={ev => setEmail(ev.target.value)} />
              </div>
              <div className="space-y-2">
                <Label htmlFor="invite-role">Role</Label>
                <Select value={role} onValueChange={v => setRole(v as OrgRole)}>
                  <SelectTrigger id="invite-role"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {GRANTABLE_ROLES.map(r => <SelectItem key={r.value} value={r.value}>{r.label}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
              {invite.isError && (
                <Alert variant="destructive"><AlertDescription>{errorMessage(invite.error)}</AlertDescription></Alert>
              )}
            </div>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
              <Button onClick={() => invite.mutate()} disabled={invite.isPending || !email.trim()}>
                {invite.isPending && <Spinner />}
                Send invitation
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>

        {organization.branches.length > 0 && (
          <p className="text-xs text-muted-foreground">
            <Building2 className="mr-1 inline size-3" aria-hidden="true" />
            Branch-scoped invitations are not yet available here; invited staff can reach the whole school.
          </p>
        )}
      </CardContent>
    </Card>
  )
}

export function SchoolSettingsPage() {
  const query = useQuery({ queryKey: ['organization'], queryFn: api.myOrganization })

  if (query.isPending) return <LoadingRows rows={6} />
  if (query.isError) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />

  return (
    <div className="space-y-6">
      <PageHeader
        title="School settings"
        description={`${query.data.name} · ${query.data.slug}`}
      />
      <SettingsForm organization={query.data} />
      <BranchesCard organization={query.data} />
      <InvitationsCard organization={query.data} />
    </div>
  )
}
