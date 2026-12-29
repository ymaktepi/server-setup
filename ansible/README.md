# Proxmox Ansible setup scripts

Following tutorials [here](https://www.techtutorials.tv/sections/promox/proxmox-how-to-automate-using-ansible/)
and [here](https://www.techtutorials.tv/sections/promox/automate-vm-creation-on-proxmox-with-ansible/)

## Update everything

```bash
ansible all -m apt -a "upgrade=yes update_cache=yes cache_valid_time=86400" --become
```

## Collections

Required collections are pinned directly to upstream GitHub commit SHAs in
`requirements.yml` so installation does not depend on `galaxy.ansible.com`.
When setting up a fresh machine (or running `ansible-core` without the full
`ansible` community bundle), install them without contacting Galaxy:

```bash
ansible-galaxy collection install -r requirements.yml --no-deps
```

## Password management

Secrets are sops+age encrypted, sharing the same age identity and root-level
`.sops.yaml` config as `tofu/`'s Terraform secrets — see
[`../tofu/README.md`](../tofu/README.md) for one-time age key setup if you
haven't already got `SOPS_AGE_KEY_FILE` exported.

Once your key is a recipient, no extra step is needed to *run* playbooks: the
`community.sops` vars plugin (enabled in `ansible.cfg`) decrypts
`inventory/group_vars/all/vault.sops.yaml` transparently, the same way
`ansible-vault` used to auto-decrypt `vault-file`. Every role/template still
references secrets as plain `{{ variable_name }}`.

To edit secrets: `sops inventory/group_vars/all/vault.sops.yaml` (opens
`$EDITOR` with decrypted content, re-encrypts on save per `.sops.yaml`'s
rule). To add a new recipient (new machine or collaborator): they generate
their own age key and send you the *public* key, you add it to the
repo-root `.sops.yaml`'s `key_groups`, then run `sops updatekeys
inventory/group_vars/all/vault.sops.yaml` (and the same for
`../tofu/secrets.enc.yaml`, since both files share that one `.sops.yaml`).

This replaces the old `ansible-vault` + `password_file` setup (migrated;
`vault-file` and `password_file` no longer exist).

## Inventory

Only contains the proxmox host for now.

## Playbooks

### Root

- `update_all.yml` - Runs all update playbooks in sequence

### pve/ - Proxmox host management

- `pve/pve_onboard.yml` - Initial Proxmox setup (installs sudo, creates ansible user, adds SSH key)
- `pve/pve_mounts.yml` - Configure CIFS mounts for LXC shares
- `pve/update_pve.yml` - Update Proxmox packages and install dependencies

### provisioning/

- `provisioning/add_ssh_key_to_host.yml` - Copy SSH key to hosts

Containers and VMs themselves are created by OpenTofu (`../tofu/`, modules
`lxc` and `vms`); these playbooks only install software inside them.

### update/ - Update specific containers

- `update/update_arr.yml` - Update ARR stack containers (Sonarr, Radarr, etc.)
- `update/update_gpu.yml` - Update GPU-related containers
- `update/update_infomaniak.yml` - Update Infomaniak containers
- `update/update_jumphost_cts.yml` - Update Jumphost container
- `update/update_k3s.yml` - Update K3s cluster
- `update/update_minix.yml` - Update Minix container
- `update/update_networkcheckers_cts.yml` - Update Network Checkers container
- `update/update_nextcloud.yml` - Update Nextcloud container
- `update/update_other_cts.yml` - Update other miscellaneous containers
- `update/update_rsync_backup_cts.yml` - Update Rsync backup container
- `update/update_traefik_cts.yml` - Update Traefik container
- `update/update_gatus_cts.yml` - Update Gatus container (status pages, uptime checks)

## Preparing Proxmox

### Base proxmox onboarding: `pve/pve_onboard.yml`

- Installs sudo
- Creates an ansible user, sets ssh key (from default ssh key in home folder), adds it to sudoers (via
  the `files/sudoers_ansible` local file).

To run it:

```bash
ansible-playbook playbooks/pve/pve_onboard.yml -e 'ansible_user=root'
```

To test the key was moved and that you can connect using the ansible user:

```bash
# note: the ansible user is set in the inventory file
ansible pvenodes -m ping
```

- Create a new user in the UI, name: `ansible`, rest is default.
- In Datacenter -> Permissions, hit "Add->User Permissions", select '/' and the `ansible` user, map it to admin.
- Create an API Token in the UI, for the `ansible` user. Uncheck privilege separation.

> Note: how to add zfs support for isos folder  
> `zfs create hdd-8tb-raid/isos`  
> `zfs set compression=zstd hdd-8tb-raid/isos`  
> `zfs set relatime=on hdd-8tb-raid/isos`  
> `pvesm add dir isos --content iso --is_mountpoint  yes --shared 0 --path "/hdd-8tb-raid/isos/"`
> you may want to add other types than just iso above

Configure `/etc/network/interfaces` to have a bridge that is vlan-aware:
```text
iface vmbr0 inet static
        address 10.10.0.100/23
        gateway 10.10.0.1
        bridge-ports enp5s0
        bridge-stp off
        bridge-fd 0
        # here
        bridge-vlan-aware yes
        bridge-vids 2-4094
        # to here
```

Open the secrets file (see "Password management" above for the age/sops
setup):

```bash
sops inventory/group_vars/all/vault.sops.yaml
```

Write down your secrets inside it (flat variable names, matched by
`{{ variable_name }}` everywhere they're used):

```yaml
api_user: ansible@pam
api_token_name: ansible-token
api_token: whatever
```

### Update Proxmox: `pve/update_pve.yml`

Update packages and install dependencies in Proxmox.

```bash
ansible-playbook playbooks/pve/update_pve.yml
```

### Mounts: `pve/pve_mounts.yml`

Configure CIFS mounts for LXC shares.

```bash
ansible-playbook playbooks/pve/pve_mounts.yml
```

### Update Containers: `update/update_*_cts.yml`

```bash
ansible-playbook playbooks/update/update_gatus_cts.yml
```

```bash
ansible-playbook playbooks/update/update_networkcheckers_cts.yml
```

```bash
ansible-playbook playbooks/update/update_traefik_cts.yml
```

```bash
ansible-playbook playbooks/update/update_jumphost_cts.yml
```

### Update all: `update_all.yml`

Run all update playbooks in sequence, for VMs, CTs **and** Proxmox nodes.

```bash
ansible-playbook playbooks/update_all.yml
```

## Jumphost config

To grant access to other users, a jumphost service is put in place. It can _only_ be used as a jump proxy to reach
other VMs. You can either do `ssh -J jumper@jumphost user@targethost`, or use the following config:

```conf
Host targethost
    ProxyJump jumphost
    HostName <target-hostname>
    User <target-user>

Host jumphost
    HostName <jumphost-hostname>
    User jumper
```

### Add ssh key to host

Put pub key in `files` folder then:

```bash
ansible-playbook playbooks/provisioning/add_ssh_key_to_host.yml -e '{"ssh_copy_hosts": "traefik_default:networkcheckers:gatus", "ssh_copy_user": "root", "ssh_copy_filename": "key-name.pub"}'
```
