import { describe, expect, it } from 'vitest'
import { GRANTABLE_ROLES, settingsSchema } from './SchoolSettingsPage'

describe('staff invitation roles', () => {
  it('never offers platform authority', () => {
    // The backend refuses super_admin from an organization endpoint. Offering it here
    // would promise an action that cannot succeed, and an escalation path if that
    // backend check were ever weakened.
    expect(GRANTABLE_ROLES.map(r => r.value)).not.toContain('super_admin')
  })

  it('covers the five roles a school can actually grant', () => {
    expect(GRANTABLE_ROLES.map(r => r.value).sort()).toEqual(
      ['hr_manager', 'interviewer', 'principal', 'reviewer', 'school_admin'],
    )
  })

  it('gives every role a human label rather than the raw value', () => {
    for (const role of GRANTABLE_ROLES) {
      expect(role.label).toBeTruthy()
      expect(role.label).not.toBe(role.value)
    }
  })
})

describe('school settings validation', () => {
  const valid = {
    name: 'Dawood Public School',
    primary_color: '#14532d',
    secondary_color: '',
    contact_email: '',
    contact_phone: '',
    recording_retention_days: '',
    report_retention_days: '',
  }

  it('accepts a complete form with blanks for the optional fields', () => {
    expect(settingsSchema.safeParse(valid).success).toBe(true)
  })

  it('requires a school name', () => {
    expect(settingsSchema.safeParse({ ...valid, name: '  ' }).success).toBe(false)
  })

  it('rejects a colour that is not hex', () => {
    expect(settingsSchema.safeParse({ ...valid, primary_color: 'deep green' }).success).toBe(false)
    expect(settingsSchema.safeParse({ ...valid, primary_color: '#14532' }).success).toBe(false)
  })

  it('accepts both 3- and 6-digit hex', () => {
    expect(settingsSchema.safeParse({ ...valid, primary_color: '#0a0' }).success).toBe(true)
    expect(settingsSchema.safeParse({ ...valid, primary_color: '#00aa00' }).success).toBe(true)
  })

  it('rejects a retention window of zero or below', () => {
    // A window of 0 would mean "delete immediately", which must not be reachable by typo.
    expect(settingsSchema.safeParse({ ...valid, recording_retention_days: '0' }).success).toBe(false)
    expect(settingsSchema.safeParse({ ...valid, recording_retention_days: '-5' }).success).toBe(false)
  })

  it('accepts the DPS policy windows from the specification', () => {
    expect(settingsSchema.safeParse({ ...valid, recording_retention_days: '7', report_retention_days: '90' }).success).toBe(true)
  })

  it('treats a blank retention window as "use the platform default"', () => {
    const parsed = settingsSchema.safeParse({ ...valid, recording_retention_days: '' })
    expect(parsed.success).toBe(true)
  })

  it('rejects an invalid contact email but allows none at all', () => {
    expect(settingsSchema.safeParse({ ...valid, contact_email: 'not-an-email' }).success).toBe(false)
    expect(settingsSchema.safeParse({ ...valid, contact_email: '' }).success).toBe(true)
    expect(settingsSchema.safeParse({ ...valid, contact_email: 'office@school.edu.pk' }).success).toBe(true)
  })
})
