output "cloud_run_service_url" {
  description = "HTTPS endpoint for the Church Service Slide Builder Web Chatbot UI."
  value       = google_cloud_run_v2_service.chatbot_web.uri
}

output "runtime_service_account_email" {
  description = "Least-privilege service account attached to Cloud Run & Vertex AI."
  value       = google_service_account.agent_runtime.email
}

output "artifact_registry_repository" {
  description = "Artifact Registry path for pushing container builds."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.app_repo.repository_id}"
}

output "secret_manager_secret_ids" {
  description = "Secret Manager secret IDs provisioned for runtime injection."
  value       = sort(keys(google_secret_manager_secret.app_secrets))
}
