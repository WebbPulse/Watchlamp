terraform {
  required_version = ">= 1.14.8, <= 1.16.5"

  required_providers {
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.0"
    }

    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.46"
    }
  }
}
