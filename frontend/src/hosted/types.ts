// Mirrors src/easymigrate/web/routes.py (WebState, AwsInfo, /api/aws/setup).
import type { ProjectState } from '../api/types'

export interface AwsInfo {
  region: string | null
  role_arn: string | null
  account_id: string | null
}

export interface HostedState extends ProjectState {
  aws: AwsInfo | null
  suggested_gcp_region: string | null
  expires_at: string
}

export interface AwsSetup {
  external_id: string
  stack_name: string
  role_name: string
  template_url: string
  regions: string[]
  quick_create_url: string
}

export interface HostedPageProps {
  project: {
    state: HostedState | null
    refresh: () => void
    activeJob: ProjectState['active_job']
  }
}

export interface PlanView {
  add: number
  change: number
  destroy: number
  changed_or_destroyed: string[]
  resources: { address: string; action: string }[]
  findings: { level: string; code: string; message: string; subject: string | null }[]
  fingerprint: string | null
  gcp_project: string | null
  gcp_region: string | null
  plan_text: string
}

export interface GcpConnection {
  project: string
  sa_email: string
  enable_command: string
  grant_command: string
}

export interface DestroyPreview {
  gcp_project: string
  addresses: string[]
  protected: string[]
  at: string
}

export interface TransferState {
  enabled: boolean
  source?: string
  signed_in: boolean
  gcp: GcpConnection | null
  gcp_region: string | null
  plan: PlanView | null
  applied: boolean
  has_resources: boolean
  preview: DestroyPreview | null
  database_variables: string[]
}
