# =============================================================================
# Church Service Slide Builder — Google Cloud Infrastructure as Code (Terraform)
# Provisions:
#   - Required GCP APIs (Vertex AI, Secret Manager, Cloud DLP, Cloud Trace,
#     Cloud Logging, Cloud Run, Artifact Registry, Google Drive & Slides)
#   - Dedicated least-privilege runtime Service Account & IAM roles
#   - Secret Manager secret containers (zero hardcoded secret values)
#   - Artifact Registry Docker repository
#   - Cloud Run v2 service hosting the FastAPI Web Chatbot UI + ADK backend
# =============================================================================

locals {
  required_apis = toset([
    "aiplatform.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudtrace.googleapis.com",
    "dlp.googleapis.com",
    "drive.googleapis.com",
    "logging.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "slides.googleapis.com",
  ])

  runtime_roles = toset([
    "roles/aiplatform.user",
    "roles/cloudtrace.agent",
    "roles/dlp.user",
    "roles/logging.logWriter",
    "roles/secretmanager.secretAccessor",
  ])

  secret_names = toset([
    "gemini-api-key",
    "worship-template-slides-url",
    "model-armor-template-name",
    "database-url",
  ])
}

resource "google_project_service" "enabled_apis" {
  for_each           = local.required_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_service_account" "agent_runtime" {
  account_id   = "${var.service_name}-sa"
  display_name = "Church Service Slide Builder ADK Runtime Service Account"
  description  = "Least-privilege service account for ADK agents, Cloud DLP, Cloud Trace, and Secret Manager."
}

resource "google_project_iam_member" "agent_runtime_roles" {
  for_each = local.runtime_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.agent_runtime.email}"
}

resource "google_secret_manager_secret" "app_secrets" {
  for_each  = local.secret_names
  secret_id = each.value

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_artifact_registry_repository" "app_repo" {
  location      = var.region
  repository_id = var.service_name
  description   = "Container images for Church Service Slide Builder (Web Chatbot + ADK)."
  format        = "DOCKER"

  depends_on = [google_project_service.enabled_apis]
}

resource "google_cloud_run_v2_service" "chatbot_web" {
  name     = var.service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.agent_runtime.email

    scaling {
      min_instance_count = 0
      max_instance_count = 5
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8000
      }

      env {
        name  = "GCP_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "GCP_LOCATION"
        value = var.region
      }
      env {
        name  = "USE_SECRET_MANAGER"
        value = "true"
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "true"
      }
      env {
        name  = "ENABLE_CLOUD_DLP"
        value = tostring(var.enable_cloud_dlp)
      }
      env {
        name  = "MODEL_PRO"
        value = var.model_pro
      }
      env {
        name  = "MODEL_FLASH"
        value = var.model_flash
      }
      env {
        name  = "GOOGLE_SLIDES_DRY_RUN"
        value = "false"
      }
      env {
        name  = "OTEL_SERVICE_NAME"
        value = var.service_name
      }

      env {
        name = "GOOGLE_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.app_secrets["gemini-api-key"].secret_id
            version = "latest"
          }
        }
      }

      liveness_probe {
        http_get {
          path = "/health"
        }
      }
    }
  }

  depends_on = [
    google_project_service.enabled_apis,
    google_project_iam_member.agent_runtime_roles,
  ]
}
