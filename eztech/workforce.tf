resource "aws_cognito_user_pool" "workforce" {
  name                = "${var.project_name}-workforce"
  username_attributes = ["email"]
  deletion_protection = "ACTIVE"

  admin_create_user_config {
    allow_admin_create_user_only = true
  }

  password_policy {
    minimum_length    = 12
    require_lowercase = true
    require_uppercase = true
    require_numbers   = true
    require_symbols   = true
  }
}

resource "aws_cognito_user_pool_domain" "workforce" {
  domain       = "${var.project_name}-workforce-${data.aws_caller_identity.current.account_id}"
  user_pool_id = aws_cognito_user_pool.workforce.id
}

resource "aws_cognito_user_group" "workforce" {
  for_each     = toset(["admin", "staff"])
  name         = each.key
  user_pool_id = aws_cognito_user_pool.workforce.id
}

resource "aws_cognito_user_pool_client" "workforce" {
  name                                 = "workforce-dashboard"
  user_pool_id                         = aws_cognito_user_pool.workforce.id
  generate_secret                      = false
  prevent_user_existence_errors        = "ENABLED"
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email"]
  supported_identity_providers         = ["COGNITO"]
  callback_urls                        = [for host in [var.allowed_origin, "https://www.${var.domain_name}"] : "${host}/team.html"]
  logout_urls                          = [for host in [var.allowed_origin, "https://www.${var.domain_name}"] : "${host}/team.html"]
}

resource "aws_dynamodb_table" "work_tasks" {
  name                        = "${var.project_name}-work-tasks"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "taskId"
  deletion_protection_enabled = true

  attribute {
    name = "taskId"
    type = "S"
  }
  attribute {
    name = "assignee"
    type = "S"
  }
  global_secondary_index {
    name            = "by-assignee"
    hash_key        = "assignee"
    range_key       = "taskId"
    projection_type = "ALL"
  }
  point_in_time_recovery {
    enabled = true
  }
}

resource "aws_api_gateway_authorizer" "workforce" {
  name                           = "workforce"
  rest_api_id                    = aws_api_gateway_rest_api.api.id
  type                           = "COGNITO_USER_POOLS"
  provider_arns                  = [aws_cognito_user_pool.workforce.arn]
  identity_validation_expression = "^${aws_cognito_user_pool_client.workforce.id}$"
}

resource "aws_api_gateway_resource" "workforce" {
  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_rest_api.api.root_resource_id
  path_part   = "workforce"
}

resource "aws_api_gateway_method" "workforce" {
  for_each      = toset(["GET", "POST", "OPTIONS"])
  rest_api_id   = aws_api_gateway_rest_api.api.id
  resource_id   = aws_api_gateway_resource.workforce.id
  http_method   = each.key
  authorization = each.key == "OPTIONS" ? "NONE" : "COGNITO_USER_POOLS"
  authorizer_id = each.key == "OPTIONS" ? null : aws_api_gateway_authorizer.workforce.id
}

resource "aws_api_gateway_integration" "workforce" {
  for_each                = aws_api_gateway_method.workforce
  rest_api_id             = aws_api_gateway_rest_api.api.id
  resource_id             = each.value.resource_id
  http_method             = each.key
  integration_http_method = "POST"
  type                    = "AWS_PROXY"
  uri                     = aws_lambda_function.api.invoke_arn
}

resource "aws_iam_role_policy" "workforce" {
  name = "workforce-dashboard"
  role = aws_iam_role.lambda_role.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["dynamodb:Scan", "dynamodb:GetItem", "dynamodb:UpdateItem"]
        Resource = [aws_dynamodb_table.client_applications.arn, aws_dynamodb_table.orders.arn]
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:Scan", "dynamodb:Query", "dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"]
        Resource = [aws_dynamodb_table.work_tasks.arn, "${aws_dynamodb_table.work_tasks.arn}/index/by-assignee"]
      },
      {
        Effect   = "Allow"
        Action   = ["cognito-idp:ListUsersInGroup", "cognito-idp:AdminCreateUser", "cognito-idp:AdminAddUserToGroup"]
        Resource = aws_cognito_user_pool.workforce.arn
      }
    ]
  })
}

resource "aws_s3_object" "workforce_dashboard" {
  for_each      = { "team.html" = "text/html", "team.js" = "text/javascript" }
  bucket        = aws_s3_bucket.website.id
  key           = each.key
  source        = "${path.module}/frontend/${each.key}"
  content_type  = each.value
  etag          = filemd5("${path.module}/frontend/${each.key}")
  cache_control = "no-cache"
}

resource "aws_s3_object" "workforce_config" {
  bucket       = aws_s3_bucket.website.id
  key          = "team-config.js"
  content_type = "text/javascript"
  content = "window.EZI_TEAM = ${jsonencode({
    api      = "${aws_api_gateway_stage.prod.invoke_url}/workforce"
    clientId = aws_cognito_user_pool_client.workforce.id
    auth     = "https://${aws_cognito_user_pool_domain.workforce.domain}.auth.${var.aws_region}.amazoncognito.com"
  })};"
  cache_control = "no-cache"
}

