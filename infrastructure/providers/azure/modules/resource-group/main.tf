# Resource group for one environment, with tags and an optional monthly budget (ADR-004 §3).

variable "name" {
  type = string
}

variable "location" {
  type = string
}

variable "tags" {
  type    = map(string)
  default = {}
}

variable "budget_amount" {
  description = "Monthly budget in USD. 0 turns the budget off."
  type        = number
  default     = 0
}

variable "budget_contact_emails" {
  description = "Who is told at 80 % actual and 100 % forecast spend."
  type        = list(string)
  default     = []
}

variable "budget_start_date" {
  description = "First day of the budget period, RFC 3339 (the first of a month)."
  type        = string
  default     = "2026-12-01T00:00:00Z"
}

resource "azurerm_resource_group" "this" {
  name     = var.name
  location = var.location
  tags     = var.tags
}

resource "azurerm_consumption_budget_resource_group" "this" {
  count             = var.budget_amount > 0 && length(var.budget_contact_emails) > 0 ? 1 : 0
  name              = "budget-${var.name}"
  resource_group_id = azurerm_resource_group.this.id
  amount            = var.budget_amount
  time_grain        = "Monthly"

  time_period {
    start_date = var.budget_start_date
  }

  notification {
    enabled        = true
    operator       = "GreaterThan"
    threshold      = 80
    threshold_type = "Actual"
    contact_emails = var.budget_contact_emails
  }

  notification {
    enabled        = true
    operator       = "GreaterThan"
    threshold      = 100
    threshold_type = "Forecasted"
    contact_emails = var.budget_contact_emails
  }

  lifecycle {
    ignore_changes = [time_period]
  }
}

output "name" {
  value = azurerm_resource_group.this.name
}

output "id" {
  value = azurerm_resource_group.this.id
}

output "location" {
  value = azurerm_resource_group.this.location
}
