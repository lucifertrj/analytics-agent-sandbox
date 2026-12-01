# BigQuery data-access infrastructure for the read-only sales analytics agent.
#
# Target project: evals-513200 (BigQuery Sandbox — billing disabled).
# Prerequisites (free APIs, no billing account required):
#   - iam.googleapis.com            (required for service account creation and SA IAM)
#   - iamcredentials.googleapis.com (required at runtime for SA impersonation)
#   - bigquery.googleapis.com       (already enabled)

terraform {
  required_version = ">= 1.5.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

variable "project_id" {
  description = "GCP project ID hosting the BigQuery dataset and analytics service account."
  type        = string
  default     = "evals-513200"
}

variable "region" {
  description = "Default GCP region and BigQuery dataset location."
  type        = string
  default     = "asia-south1"
}

variable "dataset_id" {
  description = "Existing BigQuery dataset ID."
  type        = string
  default     = "sales"
}

variable "table_id" {
  description = "Existing BigQuery table ID inside the sales dataset."
  type        = string
  default     = "sales_data"
}

variable "agent_sa_account_id" {
  description = "Account ID for the read-only analytics agent service account."
  type        = string
  default     = "analytics-agent"
}

variable "impersonator_email" {
  description = "Human user email permitted to impersonate the analytics agent service account."
  type        = string
  default     = "tarun@kaivid.com"
}

provider "google" {
  project = var.project_id
  region  = var.region
}

# ------------------------------------------------------------------------------
# Import existing BigQuery resources (Terraform 1.5+ declarative import blocks).
# Literal IDs are used for compatibility with Terraform 1.5+.
# ------------------------------------------------------------------------------

import {
  to = google_bigquery_dataset.sales
  id = "projects/evals-513200/datasets/sales"
}

import {
  to = google_bigquery_table.sales_data
  id = "projects/evals-513200/datasets/sales/tables/sales_data"
}

# ------------------------------------------------------------------------------
# BigQuery Dataset & Table (imported in place; never destroyed or replaced)
# ------------------------------------------------------------------------------

resource "google_bigquery_dataset" "sales" {
  project                    = var.project_id
  dataset_id                 = var.dataset_id
  location                   = var.region
  delete_contents_on_destroy = false

  # Preserve existing dataset ACLs (managed additively via google_bigquery_dataset_iam_member)
  # and BigQuery Sandbox's automatic 60-day default table expiration.
  lifecycle {
    prevent_destroy = true
    ignore_changes = [
      access,
      default_table_expiration_ms,
      default_partition_expiration_ms,
      labels,
    ]
  }
}

resource "google_bigquery_table" "sales_data" {
  project             = var.project_id
  dataset_id          = google_bigquery_dataset.sales.dataset_id
  table_id            = var.table_id
  deletion_protection = true

  # Preserve the autodetected schema from `bq load --autodetect` and
  # BigQuery Sandbox's automatic 60-day table expiration.
  lifecycle {
    prevent_destroy = true
    ignore_changes = [
      schema,
      expiration_time,
      labels,
    ]
  }
}

# ------------------------------------------------------------------------------
# Read-Only Analytics Agent Service Account (impersonation only — no SA keys)
# ------------------------------------------------------------------------------

resource "google_service_account" "analytics_agent" {
  project      = var.project_id
  account_id   = var.agent_sa_account_id
  display_name = "Analytics Agent (read-only)"
  description  = "Read-only service account for the sales analytics agent (impersonation only; no keys)."
}

# ------------------------------------------------------------------------------
# Least-Privilege IAM Bindings
# ------------------------------------------------------------------------------

# Dataset-scoped read access on `sales` (not project-level).
resource "google_bigquery_dataset_iam_member" "analytics_agent_data_viewer" {
  project    = var.project_id
  dataset_id = google_bigquery_dataset.sales.dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = "serviceAccount:${google_service_account.analytics_agent.email}"
}

# Project-level permission to run BigQuery query jobs.
resource "google_project_iam_member" "analytics_agent_job_user" {
  project = var.project_id
  role    = "roles/bigquery.jobUser"
  member  = "serviceAccount:${google_service_account.analytics_agent.email}"
}

# Allow tarun@kaivid.com to impersonate the service account via short-lived tokens.
resource "google_service_account_iam_member" "impersonator_token_creator" {
  service_account_id = google_service_account.analytics_agent.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "user:${var.impersonator_email}"
}

# ------------------------------------------------------------------------------
# Outputs
# ------------------------------------------------------------------------------

output "agent_sa_email" {
  description = "Email address of the read-only analytics agent service account."
  value       = google_service_account.analytics_agent.email
}
