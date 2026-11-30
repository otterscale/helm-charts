# otterscale

The OtterScale hub: the server, the dashboard, and the Keycloak, Valkey and Harbor they use. `values.yaml` describes each setting.

## Keycloak setup job

Keycloak imports `files/keycloak-realm.json` only when the realm does not exist yet, so a realm created by an earlier version of this chart does not get later changes to that file. With `keycloak.enabled`, a Job (`<release>-keycloak-setup`) runs after every install and upgrade and brings the realm to these settings of `files/keycloak-realm.json`:

- The roles claim (`resource_access.<dashboard client>.roles`, mapper `roles-mapper` of the dashboard client) takes only the dashboard client's roles.
- With `harbor.enabled`:
  - A `harbor-roles-mapper` on the dashboard client writes the dashboard client's roles to the top-level `harbor_roles` claim of the access token.
  - A `harbor-roles-mapper` on the Harbor client writes the same claim to the ID token, the access token and userinfo. Harbor reads its groups from it.
  - The dashboard client has a role named after `harborOIDC.adminGroup` (`harbor_admin` by default), and the top-level group of that name holds it. Holders of that role are Harbor admins.

The Job checks each setting first and changes only what differs, so it changes nothing on a realm that already has them. It leaves everything else alone, and does not remove anything. It uses Keycloak's own image and the admin credentials Keycloak was started with (`KC_BOOTSTRAP_ADMIN_USERNAME` from the ConfigMap `<release>-keycloak-env`, `KC_BOOTSTRAP_ADMIN_PASSWORD` from the Secret `<release>-keycloak-admin`), and never prints the password.

The Job stays until the next install or upgrade, and its log (see below) shows what it changed.

### When it fails

Helm waits for the Job, and the install or upgrade fails when the Job fails. Helm, and tools that run it such as aidpx, report only that the Job failed; the reason is in the Job's log. Its last lines name the step that failed and why:

```sh
kubectl -n <namespace> logs job/<release>-keycloak-setup
# release otterscale in otterscale-system:
kubectl -n otterscale-system logs job/otterscale-keycloak-setup
```

The usual reasons:

- **Keycloak does not answer** within `keycloakSetup.waitSeconds` (600 by default). The Job waits for Keycloak, and tries again when Keycloak stops answering mid-run, as it does while an upgrade replaces its pod. Helm's `--timeout` must be longer than `waitSeconds`, or Helm gives up first and reports only a timeout.
- **The admin login fails.** Keycloak takes `KC_BOOTSTRAP_ADMIN_PASSWORD` only when it first creates the admin user. If that user's password was changed in Keycloak since, put the current password in the Secret `<release>-keycloak-admin`, or turn the Job off and make the settings by hand.
- **The realm or a client is missing.** For example, Harbor was turned on after the realm was created, so the realm has no Harbor client.
- **A mapper of the same name is of another type.** The Job does not change the type of a mapper it did not create. Rename or remove that mapper.

After fixing the cause, run the upgrade again.

### Turning it off

Set `keycloakSetup.enabled: false` for a Keycloak you manage yourself, and make the settings above by hand. In the Keycloak admin console, realm `otterscale` by default:

1. **Clients** > the dashboard client (`otterscale-dashboard`) > **Client scopes** > `otterscale-dashboard-dedicated` > `roles-mapper`: set **Client ID** to the dashboard client, and save.

With Harbor, also:

2. In the same dedicated scope, **Add mapper** > **By configuration** > **User Client Role**: name `harbor-roles-mapper`, **Client ID** the dashboard client, **Token Claim Name** `harbor_roles`, **Claim JSON Type** `String`, **Multivalued** on, **Add to access token** and **Add to token introspection** on, **Add to ID token**, **Add to userinfo** and **Add to lightweight access token** off.
3. **Clients** > the Harbor client (`otterscale-harbor`) > **Client scopes** > `otterscale-harbor-dedicated`: add the same mapper, but with **Add to ID token** and **Add to userinfo** on too.
4. **Clients** > the dashboard client > **Roles** > **Create role**: the value of `harborOIDC.adminGroup`.
5. **Groups** > the group of that name > **Role mapping** > **Assign role** > **Client roles**: the role of step 4.

`files/keycloak-realm.json` has the exact values.

### What changes on an existing install

The first run on a realm from an earlier chart changes what users get:

- The roles claim loses the roles of other clients, such as `account`'s default roles (`manage-account`, `view-profile` and others). The server turns that claim into cluster groups, so `oidc:manage-account` and the like go away, and a role named `admin` under another client no longer makes its holders platform admins. Bindings made to those groups stop working.
- Harbor reads its groups from `harbor_roles`, the dashboard client's roles, instead of Keycloak group names.
- Members of the Harbor admin group are Harbor admins also when they use Harbor through the dashboard. Before, they were Harbor admins only when they logged in to Harbor directly.

Users get the new claims at their next token, within the access token lifespan (5 minutes by default). Harbor reads its OIDC settings only at startup; the upgrade restarts harbor-core.
