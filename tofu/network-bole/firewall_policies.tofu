# Bole-specific firewall policies (they point at particular hosts). The
# shared ones are in modules/unifi_site.
#
# Literal IPs name their core-stack container in a comment; this stack mustn't
# depend on core's state.

locals {
  zone_ids = module.site.zone_ids
}

# The DMZ Traefik serves status.courgettes.club from the public Gatus
# instance. Only that container: traefik_default would give it every internal
# UI by Host header (and the gatus CT's nginx only hands this Traefik the
# public instance).
resource "unifi_firewall_policy" "dmz_allow_traefik_forward" {
  name                 = "Allow Traefik Forward"
  description          = "status website (public Gatus only)"
  action               = "ALLOW"
  protocol             = "tcp"
  create_allow_respond = true

  source = {
    zone_id         = local.zone_ids["Dmz"]
    matching_target = "IP"
    ips             = ["10.10.5.250"] # core: traefik_dmz
  }
  destination = {
    zone_id            = local.zone_ids["Internal"]
    matching_target    = "IP"
    ips                = ["10.10.0.243"] # core: gatus (nginx)
    port_matching_type = "SPECIFIC"
    port               = "443"
  }
}

# The DMZ Traefik serves jellyfin.courgettes.club from minix's nginx. That
# nginx also fronts paperless, but only lets traefik_default reach it.
resource "unifi_firewall_policy" "dmz_allow_traefik_jellyfin" {
  name                 = "Allow Traefik Jellyfin"
  description          = "jellyfin website (minix nginx)"
  action               = "ALLOW"
  protocol             = "tcp"
  create_allow_respond = true

  source = {
    zone_id         = local.zone_ids["Dmz"]
    matching_target = "IP"
    ips             = ["10.10.5.250"] # core: traefik_dmz
  }
  destination = {
    zone_id            = local.zone_ids["Internal"]
    matching_target    = "IP"
    ips                = ["10.10.0.201"] # minix (site.tofu reservation)
    port_matching_type = "SPECIFIC"
    port               = "443"
  }
}

# The DMZ Traefik fronts ollama/strata.local-dmz.courgettes.club via the
# gpu_wake proxy on VLAN 1, which wakes `proxmox` + `gpu` VM on demand.
# gpu_wake's nginx only exposes the LLM proxy vhost to traefik_dmz; the
# control UI (gpu.local.courgettes.club) is restricted to traefik_default.
resource "unifi_firewall_policy" "dmz_allow_traefik_gpu_wake" {
  name                 = "Allow Traefik GPU Wake"
  description          = "LLM wake-on-request proxy (gpu_wake nginx)"
  action               = "ALLOW"
  protocol             = "tcp"
  create_allow_respond = true

  source = {
    zone_id         = local.zone_ids["Dmz"]
    matching_target = "IP"
    ips             = ["10.10.5.250"] # core: traefik_dmz
  }
  destination = {
    zone_id            = local.zone_ids["Internal"]
    matching_target    = "IP"
    ips                = ["10.10.0.242"] # core: gpu_wake (nginx)
    port_matching_type = "SPECIFIC"
    port               = "443"
  }
}
