# Bole: the main site (Proxmox cluster, DMZ, DNS). Shared names/VLANs/zones,
# SSIDs, generic firewall policies and settings live in modules/unifi_site;
# everything here is Bole-specific.
#
# Subnets/gateways match the network_testing_* containers in core/main.tofu,
# which probe the isolation between these VLANs.
module "site" {
  source = "../modules/unifi_site"

  networks = {
    default       = { subnet = "10.10.0.1/23", dhcp_start = "10.10.1.0", dhcp_stop = "10.10.1.254" }
    entertainment = { subnet = "10.10.2.1/24", dhcp_start = "10.10.2.6", dhcp_stop = "10.10.2.254" }
    guest         = { subnet = "10.10.3.1/24", dhcp_start = "10.10.3.6", dhcp_stop = "10.10.3.254" }
    crusted       = { subnet = "10.10.4.1/24", dhcp_start = "10.10.4.6", dhcp_stop = "10.10.4.254" }
    dmz = {
      subnet            = "10.10.5.1/24"
      dhcp_start        = "10.10.5.6"
      dhcp_stop         = "10.10.5.254"
      ipv6_pd_interface = "wan" # only network with IPv6 (prefix delegation from the 10gb WAN1)
    }
  }

  wlan_passphrases = var.unifi_wlan_passphrases

  clients = {
    # --- Default (10.10.0.0/23) ---
    netgear_switch = { mac = "54:07:7d:1d:fa:d1", name = "Netgear GS108Ev4", fixed_ip = "10.10.0.99", dns = "netgear.nico" }
    proxmox1       = { mac = "74:56:3c:e6:6c:bd", fixed_ip = "10.10.0.100", dns = "proxmox.nico" }
    proxmox2       = { mac = "98:fa:9b:82:61:fb", name = "proxmox2", fixed_ip = "10.10.0.101", dns = "node2.nico" }
    proxmox3       = { mac = "f8:75:a4:9b:85:fa", name = "proxmox3", fixed_ip = "10.10.0.103", dns = "node3.nico" }
    proxmox4       = { mac = "98:fa:9b:82:6a:43", name = "proxmox4", fixed_ip = "10.10.0.102", dns = "node4.nico" }
    minix          = { mac = "a0:1e:0b:14:af:39", fixed_ip = "10.10.0.201", dns = "minix.nico" }
    synology_nic2  = { mac = "90:09:d0:56:92:12", fixed_ip = "10.10.0.251", dns = "nas-2.nico" } # Garage S3 (tofu state backend)
    synology_nic1  = { mac = "90:09:d0:56:92:11", fixed_ip = "10.10.0.252", dns = "nas-1.nico" }

    # This laptop, fixed at .20/.21 on both sites so the other site's VPN
    # allows can match it.
    laptop_wifi     = { mac = "56:73:7b:48:30:24", name = "Laptop (Wi-Fi)", fixed_ip = "10.10.0.20" }    # macOS private MAC for "Appa"
    laptop_ethernet = { mac = "50:a0:30:0f:75:7b", name = "Laptop (Ethernet)", fixed_ip = "10.10.0.21" } # USB LAN adapter

    # --- Crusted (10.10.4.0/24) ---
    mystrom_main   = { mac = "b4:8a:0a:b5:33:00", name = "mystrom main", fixed_ip = "10.10.4.48" }
    mystrom_pc     = { mac = "08:3a:8d:94:3e:4c", name = "msytrom PC", fixed_ip = "10.10.4.54" }
    mystrom_server = { mac = "c8:f0:9e:be:12:10", name = "mystrom server", fixed_ip = "10.10.4.103" }
  }

  # Routes into the Site Magic tunnel (Site Magic doesn't install them itself).
  # peer_name is the tunnel entry's name here: Salon's gateway name when the
  # connection was made ("UDR7"), not its current one - update it if Site
  # Magic is ever re-created.
  site_to_site = { peer_name = "UDR7", remote_cidrs = ["10.20.0.0/16"] }

  # What Salon may open towards Bole over the tunnel; everything else from the
  # VPN into Internal/Dmz/Gateway/Hotspot is blocked.
  vpn_lockdown = true
  vpn_inbound_allow = {
    # The laptop, when at the other site: everything here except gateway SSH
    # (the gateway only on 443, for the UniFi UI/API). Its reservations there
    # keep it on these addresses (Wi-Fi uses macOS's per-SSID private MAC -
    # "Private Wi-Fi address" must stay Fixed, not Rotating, for Appa).
    laptop_internal = {
      name     = "Allow Laptop (Internal)"
      src_ips  = ["10.20.0.20", "10.20.0.21"] # laptop Wi-Fi, Ethernet
      protocol = "all"
    }
    laptop_dmz = {
      name     = "Allow Laptop (Dmz)"
      src_ips  = ["10.20.0.20", "10.20.0.21"]
      zone     = "Dmz"
      protocol = "all"
    }
    laptop_restricted = {
      name     = "Allow Laptop (Restricted)"
      src_ips  = ["10.20.0.20", "10.20.0.21"]
      zone     = "Restricted"
      protocol = "all"
    }
    laptop_gateway = {
      name    = "Allow Laptop (Gateway UI)"
      src_ips = ["10.20.0.20", "10.20.0.21"]
      zone    = "Gateway"
      ports   = "443"
    }
    salon_printer_to_nas = {
      name    = "Allow Salon Printer to NAS"
      src_ips = ["10.20.1.125"]                # Salon: brother_printer (scan to FTP)
      dst_ips = ["10.10.0.251", "10.10.0.252"] # synology_nic2, synology_nic1
      ports   = "21,55536-55899"               # FTP control + DSM's default passive data range
    }
    salon_dns = {
      name     = "Allow Salon DNS"
      src_ips  = ["10.20.0.0/16"]               # Salon's clients get dns1/dns2 via DHCP (network-salon)
      dst_ips  = ["10.10.0.245", "10.10.0.244"] # bootstrap: dns1, dns2
      protocol = "tcp_udp"
      ports    = "53"
    }
    salon_default_to_traefik = {
      name    = "Allow Salon Default to Traefik"
      src_ips = ["10.20.0.0/23"] # Salon's trusted Default network (not Guest/Entertainment/Crusted)
      dst_ips = ["10.10.0.250"]  # core: traefik_default - fronts all internal web UIs
      ports   = "80,443"
    }
    salon_tv_to_traefik = {
      name    = "Allow Salon TV to Traefik"
      src_ips = ["10.20.2.237"] # Salon: samsung_tv
      dst_ips = ["10.10.0.250"] # core: traefik_default
      ports   = "80,443"
    }
  }

  # Inbound into the DMZ on the 10gb uplink (WAN1). Targets are core/compute
  # containers, as literal IPs since this stack mustn't depend on their state.
  port_forward_wan_interface = "wan"
  port_forwards = {
    ssh_jumphost       = { name = "ssh-jumphost", wan_port = "2222", fwd_ip = "10.10.5.252", fwd_port = "22", logging = true }             # core: jumphost
    http_https_traefik = { name = "http-https-traefik", wan_port = "80,443", fwd_ip = "10.10.5.250", fwd_port = "80,443", logging = true } # core: traefik_dmz
    factorio           = { name = "factorio", wan_port = "34197,27015", fwd_ip = "10.10.5.248", fwd_port = "34197,27015" }                 # compute: game_server
    satisfactory       = { name = "satisfactory", wan_port = "7777", fwd_ip = "10.10.5.248", fwd_port = "7777" }                           # compute: game_server
    ark                = { name = "ark", wan_port = "7778", fwd_ip = "10.10.5.248", fwd_port = "7778" }                                    # compute: game_server (RCON 27020 stays LAN-only)
  }
}

# Re-purposed the old pbs box (98:fa:9b:82:6a:43) as proxmox4; move in-place so
# skip_forget_on_destroy doesn't leave a duplicate client entry in UniFi.
moved {
  from = module.site.unifi_client.this["pbs"]
  to   = module.site.unifi_client.this["proxmox4"]
}
