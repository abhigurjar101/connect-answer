terraform {
  required_version = ">= 1.6.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

variable "aws_region" {
  type    = string
  default = "us-east-1"
}

variable "name_prefix" {
  type    = string
  default = "connect-answer"
}

variable "mail_domain" {
  type = string
}

resource "aws_s3_bucket" "objects" {
  bucket = "${var.name_prefix}-objects"
}

resource "aws_s3_bucket_public_access_block" "objects" {
  bucket                  = aws_s3_bucket.objects.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_ses_domain_identity" "mail" {
  domain = var.mail_domain
}

data "aws_iam_policy_document" "app" {
  statement {
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.objects.arn}/*"]
  }

  statement {
    actions   = ["ses:SendEmail", "ses:SendRawEmail"]
    resources = ["*"]
  }
}

resource "aws_iam_user" "app" {
  name = "${var.name_prefix}-app"
}

resource "aws_iam_user_policy" "app" {
  name   = "${var.name_prefix}-app"
  user   = aws_iam_user.app.name
  policy = data.aws_iam_policy_document.app.json
}

output "object_bucket" {
  value = aws_s3_bucket.objects.bucket
}

output "ses_verification_token" {
  value = aws_ses_domain_identity.mail.verification_token
}
