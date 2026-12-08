"""The hosted free migration report (EasyMigrate's public site).

Read-only: it scans a visitor's AWS through a role they create, and hands back the GCP
Terraform and report. It has no plan/apply/destroy and never holds GCP credentials.
"""
