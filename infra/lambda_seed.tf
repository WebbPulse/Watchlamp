data "archive_file" "lambda_seed" {
  type             = "zip"
  output_path      = "${path.module}/.terraform/watchlamp-lambda-seed.zip"
  output_file_mode = "0755"

  source {
    filename = "run.sh"
    content  = "#!/bin/sh\necho 'watchlamp: no build has been published to this function yet' >&2\nexit 1\n"
  }
}

resource "aws_s3_object" "lambda_seed" {
  bucket       = local.lambda_artifact_bucket_name
  key          = var.bootstrap_artifact_s3_key
  source       = data.archive_file.lambda_seed.output_path
  source_hash  = data.archive_file.lambda_seed.output_base64sha256
  content_type = "application/zip"
}

resource "aws_s3_object" "check_confirmer_seed" {
  provider = aws.use1

  bucket       = module.check_confirmer_artifacts.bucket
  key          = var.bootstrap_artifact_s3_key
  source       = data.archive_file.lambda_seed.output_path
  source_hash  = data.archive_file.lambda_seed.output_base64sha256
  content_type = "application/zip"
}

removed {
  from = aws_s3_object_copy.check_confirmer_bootstrap

  lifecycle {
    destroy = false
  }
}
