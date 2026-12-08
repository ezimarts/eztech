resource "aws_s3_bucket" "website" {
  bucket        = var.website_bucket_name
  force_destroy = false

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_public_access_block" "website" {
  bucket                  = aws_s3_bucket.website.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_cloudfront_origin_access_control" "website" {
  name                              = "eztech-website-oac"
  description                       = "CloudFront access to the private website bucket"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_s3_object" "index" {
  bucket        = aws_s3_bucket.website.id
  key           = "index.html"
  source        = "${path.module}/frontend/homepage.html"
  content_type  = "text/html"
  etag          = filemd5("${path.module}/frontend/homepage.html")
  cache_control = "no-cache"

  depends_on = [
    aws_s3_object.portal_script,
    aws_s3_object.portal_config,
    aws_s3_object.homepage_image,
    aws_s3_object.services_image,
    aws_s3_object.header_logo,
    aws_s3_object.brand_visuals,
  ]
}

resource "aws_s3_object" "brand_visuals" {
  for_each = toset(["eziwebtech.png", "eziwebtech-1.png"])

  bucket        = aws_s3_bucket.website.id
  key           = each.key
  source        = "${path.module}/${each.key}"
  content_type  = "image/png"
  etag          = filemd5("${path.module}/${each.key}")
  cache_control = "no-cache"
}

resource "aws_s3_object" "homepage_image" {
  bucket        = aws_s3_bucket.website.id
  key           = "assets/ezi-cloud-consulting.png"
  source        = "${path.module}/assets/ezi-cloud-consulting.png"
  content_type  = "image/png"
  etag          = filemd5("${path.module}/assets/ezi-cloud-consulting.png")
  cache_control = "no-cache"
}

resource "aws_cloudfront_distribution" "cdn" {
  enabled             = true
  is_ipv6_enabled     = true
  aliases             = var.domain_name == "" ? [] : [var.domain_name, "www.${var.domain_name}"]
  default_root_object = "index.html"
  price_class         = "PriceClass_100"

  origin {
    domain_name              = aws_s3_bucket.website.bucket_regional_domain_name
    origin_id                = "site-origin"
    origin_access_control_id = aws_cloudfront_origin_access_control.website.id
  }

  default_cache_behavior {
    target_origin_id       = "site-origin"
    viewer_protocol_policy = "redirect-to-https"

    allowed_methods = ["GET", "HEAD", "OPTIONS"]
    cached_methods  = ["GET", "HEAD"]
    compress        = true

    forwarded_values {
      query_string = false

      cookies {
        forward = "none"
      }
    }
  }

  custom_error_response {
    error_code         = 403
    response_code      = 200
    response_page_path = "/index.html"
  }

  custom_error_response {
    error_code         = 404
    response_code      = 200
    response_page_path = "/index.html"
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = var.domain_name == "" ? true : false
    acm_certificate_arn            = var.domain_name == "" ? null : (var.hosted_zone_id != "" ? aws_acm_certificate_validation.website[0].certificate_arn : var.certificate_arn)
    ssl_support_method             = var.domain_name == "" ? null : "sni-only"
    minimum_protocol_version       = var.domain_name == "" ? "TLSv1" : "TLSv1.2_2021"
  }

  tags = local.common_tags
}

resource "aws_s3_bucket_policy" "website" {
  bucket = aws_s3_bucket.website.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "AllowCloudFrontReadOnly"
      Effect    = "Allow"
      Principal = { Service = "cloudfront.amazonaws.com" }
      Action    = "s3:GetObject"
      Resource  = "${aws_s3_bucket.website.arn}/*"
      Condition = {
        StringEquals = {
          "AWS:SourceArn" = aws_cloudfront_distribution.cdn.arn
        }
      }
    }]
  })
}

resource "aws_route53_record" "cdn" {
  count   = var.domain_name == "" || var.hosted_zone_id == "" ? 0 : 1
  zone_id = var.hosted_zone_id
  name    = var.domain_name
  type    = "A"

  alias {
    name                   = aws_cloudfront_distribution.cdn.domain_name
    zone_id                = aws_cloudfront_distribution.cdn.hosted_zone_id
    evaluate_target_health = false
  }

  allow_overwrite = true
}

resource "aws_route53_record" "cdn_www" {
  count   = var.domain_name == "" || var.hosted_zone_id == "" ? 0 : 1
  zone_id = var.hosted_zone_id
  name    = "www.${var.domain_name}"
  type    = "A"

  alias {
    name                   = aws_cloudfront_distribution.cdn.domain_name
    zone_id                = aws_cloudfront_distribution.cdn.hosted_zone_id
    evaluate_target_health = false
  }

  allow_overwrite = true
}

resource "aws_s3_object" "services_image" {
  bucket        = aws_s3_bucket.website.id
  key           = "assets/website-services-team.png"
  source        = "${path.module}/assets/website-services-team.png"
  content_type  = "image/png"
  etag          = filemd5("${path.module}/assets/website-services-team.png")
  cache_control = "no-cache"
}

resource "aws_s3_object" "header_logo" {
  bucket        = aws_s3_bucket.website.id
  key           = "assets/ezi-web-tech-logo.png"
  source        = "${path.module}/assets/ezi-web-tech-logo.png"
  content_type  = "image/png"
  etag          = filemd5("${path.module}/assets/ezi-web-tech-logo.png")
  cache_control = "no-cache"
}
