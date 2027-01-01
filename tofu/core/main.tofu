terraform {
  backend "s3" {
    bucket       = "opentofu-state"
    key          = "homelab-core.tfstate"
    region       = "garage"
    use_lockfile = true

    endpoints = {
      s3 = "https://10.10.0.251:8443"
    }

    insecure                    = true
    skip_region_validation      = true
    skip_credentials_validation = true
    use_path_style              = true
  }
}

terraform {
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "~> 0.118.1"
    }
    technitium = {
      source  = "darkhonor/technitium"
      version = "~> 1.2"
    }
  }
}

#module "proxmox" {
#  source = "../modules/proxmox"
#}

# Shared sources for container firewall rules (modules/lxc `firewall`).
locals {
  # Ansible/admin SSH: Bole Default (incl. the Tailscale vpn node) and the
  # laptop at Salon (same IPs as network-bole's vpn_inbound_allow)
  fw_admin = "10.10.0.0/23,10.20.0.20,10.20.0.21"
  fw_dmz   = "10.10.5.0/24"
  # the `monitoring` CT below, which scrapes every host's node_exporter
  fw_monitoring = "10.10.0.247"
}

variable "network_testing_memory" {
  type    = number
  default = 512
}

module "containers" {
  source = "../modules/lxc"
  containers = {
    network_testing_default_vlan = {
      ctid       = 401
      node       = "proxmox4"
      image_name = "debian-12-standard_12.12-1_amd64.tar.zst"

      cores  = 1
      cpus   = 1
      memory = var.network_testing_memory

      vlan         = 1
      ipv4mode     = "static"
      ipv4_address = "10.10.0.254/23"
      ipv4_gateway = "10.10.0.1"

      ansible_groups = ["networkcheckers"]
      ansible_vars = [
        { key = "network_type", value = "default" },
        { key = "reachable_urls", value = "https://10.10.2.254;https://10.10.3.254;https://10.10.4.254;https://10.10.5.254" },
        { key = "unreachable_urls", value = "" },
      ]
    }

    network_testing_entertainment = {
      ctid       = 402
      node       = "proxmox4"
      image_name = "debian-12-standard_12.12-1_amd64.tar.zst"

      cores  = 1
      cpus   = 1
      memory = var.network_testing_memory

      vlan         = 2
      ipv4mode     = "static"
      ipv4_address = "10.10.2.254/24"
      ipv4_gateway = "10.10.2.1"

      ansible_groups = ["networkcheckers"]
      ansible_vars = [
        { key = "network_type", value = "entertainment" },
        { key = "reachable_urls", value = "https://10.10.3.254" },
        { key = "unreachable_urls", value = "https://10.10.0.254;https://10.10.4.254;https://10.10.5.254" },
      ]
    }

    network_testing_guest = {
      ctid       = 403
      node       = "proxmox4"
      image_name = "debian-12-standard_12.12-1_amd64.tar.zst"

      cores  = 1
      cpus   = 1
      memory = var.network_testing_memory

      vlan         = 3
      ipv4mode     = "static"
      ipv4_address = "10.10.3.254/24"
      ipv4_gateway = "10.10.3.1"

      ansible_groups = ["networkcheckers"]
      ansible_vars = [
        { key = "network_type", value = "guest" },
        { key = "reachable_urls", value = "https://10.10.2.254" },
        { key = "unreachable_urls", value = "https://10.10.0.254;https://10.10.4.254;https://10.10.5.254" },
      ]
    }

    network_testing_crusted = {
      ctid       = 404
      node       = "proxmox4"
      image_name = "debian-12-standard_12.12-1_amd64.tar.zst"

      cores  = 1
      cpus   = 1
      memory = var.network_testing_memory

      vlan         = 4
      ipv4mode     = "static"
      ipv4_address = "10.10.4.254/24"
      ipv4_gateway = "10.10.4.1"

      ansible_groups = ["networkcheckers"]
      ansible_vars = [
        { key = "network_type", value = "crusted" },
        { key = "reachable_urls", value = "" },
        { key = "unreachable_urls", value = "https://10.10.0.254;https://10.10.2.254;https://10.10.3.254;https://10.10.5.254" },
      ]
    }

    network_testing_dmz = {
      ctid       = 405
      node       = "proxmox4"
      image_name = "debian-12-standard_12.12-1_amd64.tar.zst"

      cores  = 1
      cpus   = 1
      memory = var.network_testing_memory

      vlan         = 5
      ipv4mode     = "static"
      ipv4_address = "10.10.5.254/24"
      ipv4_gateway = "10.10.5.1"

      ansible_groups = ["networkcheckers"]
      ansible_vars = [
        { key = "network_type", value = "dmz" },
        { key = "reachable_urls", value = "" },
        { key = "unreachable_urls", value = "https://10.10.0.254;https://10.10.2.254;https://10.10.3.254;https://10.10.4.254" },
      ]
    }

    traefik_default = {
      ctid       = 407
      node       = "proxmox2"
      image_name = "debian-12-standard_12.2-1_amd64.tar.zst"

      cores  = 1
      cpus   = 1
      memory = 512

      vlan         = 1
      ipv4mode     = "static"
      ipv4_address = "10.10.0.250/23"
      ipv4_gateway = "10.10.0.1"

      ansible_groups = ["traefik_default", "traefik"]
    }

    traefik_dmz = {
      ctid       = 408
      node       = "proxmox3"
      image_name = "debian-12-standard_12.2-1_amd64.tar.zst"

      cores  = 1
      cpus   = 1
      memory = 512

      vlan         = 5
      ipv4mode     = "static"
      ipv4_address = "10.10.5.250/24"
      ipv4_gateway = "10.10.5.1"

      # Internet-facing: 80/443 from anywhere. Outbound into the DMZ only to
      # its backends (dmz-config.yml services); a compromised Traefik can't
      # probe the rest of the DMZ. Internet/other VLANs left to UniFi.
      firewall = {
        rules = [
          { type = "in", proto = "tcp", dport = "80,443", comment = "web (port forward + LAN)" },
          { type = "in", macro = "SSH", source = local.fw_admin, comment = "admin SSH" },
          { type = "in", macro = "Ping", source = "10.10.0.0/23", comment = "ping from Default" },
          { type = "in", proto = "tcp", dport = "8082,9100", source = local.fw_monitoring, comment = "metrics (traefik, node_exporter)" },
          # websites, arr_server, gpu, nextcloud, pocket, dvinyl
          { type = "out", proto = "tcp", dport = "443", dest = "10.10.5.249,10.10.5.247,10.10.5.102,10.10.5.246,10.10.5.100,10.10.5.245", comment = "backends" },
          { type = "out", action = "DROP", dest = local.fw_dmz, comment = "rest of the DMZ" },
        ]
      }

      ansible_groups = ["traefik_dmz", "traefik"]
    }

    jumphost = {
      ctid       = 409
      node       = "proxmox2"
      image_name = "debian-12-standard_12.2-1_amd64.tar.zst"

      cores  = 1
      cpus   = 1
      memory = 512

      vlan         = 5
      ipv4mode     = "static"
      ipv4_address = "10.10.5.252/24"
      ipv4_gateway = "10.10.5.1"

      # SSH from anywhere (WAN 2222 -> 22); onward only SSH into the DMZ
      # (the jump itself), nothing else there.
      firewall = {
        rules = [
          { type = "in", macro = "SSH", comment = "SSH (port forward + LAN)" },
          { type = "in", macro = "Ping", source = "10.10.0.0/23", comment = "ping from Default" },
          { type = "in", proto = "tcp", dport = "9100", source = local.fw_monitoring, comment = "node_exporter" },
          { type = "out", macro = "SSH", dest = local.fw_dmz, comment = "jump targets" },
          { type = "out", action = "DROP", dest = local.fw_dmz, comment = "rest of the DMZ" },
        ]
      }

      ansible_groups = ["jumphost"]
    }

    websites = {
      ctid       = 411
      node       = "proxmox2"
      image_name = "debian-12-standard_12.2-1_amd64.tar.zst"

      cores  = 1
      cpus   = 1
      memory = 512

      vlan         = 5
      ipv4mode     = "static"
      ipv4_address = "10.10.5.249/24"
      ipv4_gateway = "10.10.5.1"

      # Only Traefik serves it; everything else in the DMZ (game server,
      # jumphost...) is cut off, which UniFi can't do within one VLAN.
      firewall = {
        rules = [
          { type = "in", proto = "tcp", dport = "443", source = "10.10.5.250", comment = "core: traefik_dmz" },
          { type = "in", macro = "SSH", source = local.fw_admin, comment = "admin SSH" },
          { type = "in", macro = "Ping", source = "10.10.0.0/23", comment = "ping from Default" },
          { type = "in", proto = "tcp", dport = "9100", source = local.fw_monitoring, comment = "node_exporter" },
        ]
      }

      ansible_groups = ["websites"]
    }

    vpn = {
      ctid       = 412
      node       = "proxmox2"
      image_name = "debian-12-standard_12.2-1_amd64.tar.zst"

      cores  = 1
      cpus   = 1
      memory = 512

      vlan         = 1
      ipv4mode     = "static"
      ipv4_address = "10.10.0.248/23"
      ipv4_gateway = "10.10.0.1"

      # NetBird routing peer / exit node: needs a kernel interface (Tailscale
      # gets by in userspace mode, NetBird's netstack mode can't route)
      devices = ["/dev/net/tun"]

      ansible_groups = ["vpn"]
    }

    remote = {
      ctid       = 413
      node       = "proxmox3"
      image_name = "debian-12-standard_12.12-1_amd64.tar.zst"

      cores  = 4
      cpus   = 4
      memory = 8192
      disk   = 40

      vlan         = 1
      ipv4mode     = "static"
      ipv4_address = "10.10.0.246/23"
      ipv4_gateway = "10.10.0.1"

      ansible_groups = ["remote"]
    }

    game_server = {
      ctid       = 414
      node       = "proxmox4"
      image_name = "debian-12-standard_12.2-1_amd64.tar.zst"
      started    = true

      cores  = 6
      cpus   = 4
      memory = 22528
      disk   = 24

      vlan         = 5
      ipv4mode     = "static"
      ipv4_address = "10.10.5.248/24"
      ipv4_gateway = "10.10.5.1"

      # Game ports from anywhere; RCON (Factorio 27015/27016/tcp, ARK 27020/tcp) from Default
      # only, even though Factorio's port forward exposes 27015. Nothing into the DMZ.
      firewall = {
        rules = [
          { type = "in", proto = "udp", dport = "34197", comment = "factorio" },
          { type = "in", proto = "tcp", dport = "27015", source = "10.10.0.0/23", comment = "factorio RCON" },
          { type = "in", proto = "udp", dport = "4242", comment = "factorio 2" },
          { type = "in", proto = "tcp", dport = "27016", source = "10.10.0.0/23", comment = "factorio 2 RCON" },
          { type = "in", proto = "tcp", dport = "7777", comment = "satisfactory" },
          { type = "in", proto = "udp", dport = "7777", comment = "satisfactory" },
          { type = "in", proto = "udp", dport = "7778", comment = "ark" },
          { type = "in", proto = "tcp", dport = "27020", source = "10.10.0.0/23", comment = "ark RCON" },
          { type = "in", macro = "SSH", source = local.fw_admin, comment = "admin SSH" },
          { type = "in", macro = "SSH", source = "10.10.5.252", comment = "core: jumphost" },
          { type = "in", macro = "Ping", source = "10.10.0.0/23", comment = "ping from Default" },
          { type = "in", proto = "tcp", dport = "9100", source = local.fw_monitoring, comment = "node_exporter" },
          { type = "out", action = "DROP", dest = local.fw_dmz, comment = "rest of the DMZ" },
        ]
      }

      ansible_groups = ["game_server"]

      mounts = [
        {
          path      = "/mnt/mounted-raid/"
          volume    = "m2-noraid"
          size      = "200G"
          read_only = false
          backup    = false
        }
      ]
    }

    # VictoriaMetrics + Grafana (install_monitoring). Scrapes every home
    # host's node_exporter (firewalled CTs allow it via local.fw_monitoring).
    # No /dev/net/tun (NetBird peer): device passthrough needs root@pam, which
    # tofu's API token isn't, so the VPS isn't scraped for now.
    monitoring = {
      ctid       = 420
      node       = "proxmox3"
      image_name = "debian-12-standard_12.12-1_amd64.tar.zst"

      cores  = 2
      cpus   = 2
      memory = 2048
      disk   = 40 # ~6 months of metrics, a few GB, plus docker images

      vlan         = 1
      ipv4mode     = "static"
      ipv4_address = "10.10.0.247/23"
      ipv4_gateway = "10.10.0.1"

      ansible_groups = ["monitoring"]
    }

    # Gatus (install_gatus): uptime checks generated from the inventory and
    # the Traefik configs, Telegram alerts. Two instances: the internal one
    # (status.local) and a public-only one the DMZ Traefik serves as
    # status.courgettes.club (firewall rule in network-bole).
    gatus = {
      ctid       = 421
      node       = "proxmox2"
      image_name = "debian-12-standard_12.12-1_amd64.tar.zst"

      cores  = 1
      cpus   = 1
      memory = 512

      vlan         = 1
      ipv4mode     = "static"
      ipv4_address = "10.10.0.243/23" # .251/.252 are the Synology (network-bole reservations)
      ipv4_gateway = "10.10.0.1"

      ansible_groups = ["gatus"]
    }

    # Wake-on-request reverse proxy + control UI for the on-demand `proxmox`
    # GPU node and its `gpu` VM (install_gpu_wake). Lives on VLAN 1 so it can
    # call the Proxmox API with a least-privilege token without exposing PVE
    # to the DMZ; traefik_dmz reaches only its :443 LLM proxy vhost (UniFi
    # policy in network-bole).
    gpu_wake = {
      ctid       = 422
      node       = "proxmox3"
      image_name = "debian-12-standard_12.12-1_amd64.tar.zst"

      cores  = 1
      cpus   = 1
      memory = 512
      disk   = 8

      vlan         = 1
      ipv4mode     = "static"
      ipv4_address = "10.10.0.242/23"
      ipv4_gateway = "10.10.0.1"

      ansible_groups = ["gpu_wake"]
    }

    # DVinyl (install_dvinyl): physical media collection manager, served
    # publicly at vinyl.courgettes.club via traefik_dmz, OIDC SSO via Authelia.
    dvinyl = {
      ctid       = 423
      node       = "proxmox4"
      image_name = "debian-12-standard_12.12-1_amd64.tar.zst"

      cores  = 2
      cpus   = 2
      memory = 1024
      disk   = 16

      vlan         = 5
      ipv4mode     = "static"
      ipv4_address = "10.10.5.245/24"
      ipv4_gateway = "10.10.5.1"

      # Only traefik_dmz serves it; everything else in the DMZ is cut off in
      # both directions.
      firewall = {
        rules = [
          { type = "in", proto = "tcp", dport = "443", source = "10.10.5.250", comment = "core: traefik_dmz" },
          { type = "in", macro = "SSH", source = local.fw_admin, comment = "admin SSH" },
          { type = "in", macro = "Ping", source = "10.10.0.0/23", comment = "ping from Default" },
          { type = "in", proto = "tcp", dport = "9100", source = local.fw_monitoring, comment = "node_exporter" },
          { type = "out", action = "DROP", dest = local.fw_dmz, comment = "rest of the DMZ" },
        ]
      }

      ansible_groups = ["dvinyl"]
    }


    pocket = {
      ctid        = 500
      node        = "proxmox2"
      image_name  = "debian-12-standard_12.2-1_amd64.tar.zst"
      domain_name = ".pocket"

      cores  = 1
      cpus   = 1
      memory = 512

      vlan         = 5
      ipv4mode     = "static"
      ipv4_address = "10.10.5.100/24"
      ipv4_gateway = "10.10.5.1"

      ansible_groups = ["pocket"]

      mounts = [
        {
          path      = "/mnt/mounted-raid/"
          volume    = "synology"
          size      = "8G"
          read_only = false
          backup    = true
        }
      ]
    }

    bear = {
      ctid        = 503
      node        = "proxmox2"
      image_name  = "debian-12-standard_12.2-1_amd64.tar.zst"
      domain_name = ".bear"

      cores  = 2
      cpus   = 2
      memory = 1024

      vlan         = 5
      ipv4mode     = "static"
      ipv4_address = "10.10.5.103/24"
      ipv4_gateway = "10.10.5.1"

      ansible_groups = ["bear"]

      mounts = [
        {
          path      = "/mnt/mounted-raid/"
          volume    = "synology"
          size      = "50G"
          read_only = false
          backup    = false
        }
      ]
    }
  }
}

module "vms" {
  source = "../modules/vms"

  images = {
    debian12 = {
      url       = "https://cloud.debian.org/images/cloud/bookworm/20260923-2610/debian-12-generic-amd64-20260923-2610.qcow2"
      checksum  = "b789a983661b93ae280dcebbcecc425e7a05f15ab4a60d08e0bf130759a4f84dd26de39bd0e77e33b3f513910e5c5e84bdb335324b5138b4c43a0899a1733455"
      file_name = "core-debian-12-generic-amd64-20260923-2610.qcow2"
    }
  }

  vms = {
    # Immich (install_immich): dedicated VM rather than an LXC so Docker +
    # direct Synology CIFS mounts run natively without root@pam bind mounts.
    immich = {
      vmid = 303
      node = "proxmox2"

      cores        = 4
      memory       = 8192 # Immich recommended with ML enabled
      disk_size    = 64   # local SSD: OS, Docker images, Postgres/VectorChord, ML cache, thumbs & encoded-video
      datastore_id = "m2-noraid"
      image        = "debian12"

      started = true
      on_boot = true

      vlan         = 1
      ipv4mode     = "static"
      ipv4_address = "10.10.0.241/23"
      ipv4_gateway = "10.10.0.1"

      ansible_groups = ["immich"]
      ansible_vars   = [{ key = "ansible_user", value = "ansible" }]
    }
  }
}
