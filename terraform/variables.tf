variable "project_id" {
  description = "Google Cloud Project ID hosting the Church Service Slide Builder."
  type        = string
}

variable "region" {
  description = "Google Cloud region for Cloud Run, Artifact Registry, and Vertex AI."
  type        = string
  default     = "us-central1"
}

variable "service_name" {
  description = "Cloud Run service name for the conversational Web Chatbot UI + ADK backend."
  type        = string
  default     = "create-service-slides"
}

variable "container_image" {
  description = "Container image URI pushed to Artifact Registry."
  type        = string
  default     = "us-central1-docker.pkg.dev/PROJECT_ID/create-service-slides/app:latest"
}

variable "enable_cloud_dlp" {
  description = "Enable Google Cloud Sensitive Data Protection (Cloud DLP) PII scrubbing."
  type        = bool
  default     = true
}

variable "model_pro" {
  description = "High-reasoning Gemini model used for coordination, intake, layout, and review."
  type        = string
  default     = "gemini-2.5-pro"
}

variable "model_flash" {
  description = "Low-latency Gemini model used for BibleGateway, hymn lookup, and Slides export."
  type        = string
  default     = "gemini-2.5-flash"
}
