# otterscale

The OtterScale hub: the server, the dashboard, and the Keycloak, Valkey and Harbor they use. `values.yaml` describes each setting.

Names on this page that start with `<release>-keycloak` are for a release whose name does not contain `keycloak`. For one that does, read `<release>` in place of `<release>-keycloak`: its setup Job is `<release>-setup`.

## Trusting a directory's CA

Keycloak connects to an AD or LDAP server over LDAPS only when it trusts the CA that signed the server's certificate. For a CA that is not a public one, make the Secret `<release>-keycloak-truststore`. Keycloak loads every file in it when it starts, and keeps trusting the public CAs. The chart neither makes nor changes this Secret, so it stays through upgrades. Without it, Keycloak starts as usual.

Keycloak does not start when a file in the Secret is not a valid certificate, and then nobody can log in. Check the file first, and restart Keycloak right after you make or change the Secret, not at the next upgrade.

1. Check `ca.crt`, which may hold several PEM certificates, with the Java that Keycloak runs on:

   ```sh
   kubectl -n <namespace> exec -i <release>-keycloak-0 -c keycloak -- keytool -printcert < ca.crt
   ```

   It prints the owner and the dates of every certificate in the file. If it prints `Failed to parse input`, do not go on: Keycloak would fail on that file too.

2. Check that the CA signed the certificate of the AD or LDAP server. The output must have `Verification: OK`:

   ```sh
   openssl s_client -connect <server>:636 -CAfile ca.crt < /dev/null
   ```

3. Make the Secret, or replace it:

   ```sh
   kubectl -n <namespace> create secret generic <release>-keycloak-truststore --from-file=ca.crt \
     --dry-run=client -o yaml | kubectl apply -f -
   ```

4. Restart Keycloak, which reads the files only when it starts. With one replica, nobody can log in until it is back:

   ```sh
   kubectl -n <namespace> rollout restart statefulset <release>-keycloak
   kubectl -n <namespace> rollout status statefulset <release>-keycloak --timeout=10m
   ```

If Keycloak does not come back, `kubectl -n <namespace> logs <release>-keycloak-0 -c keycloak` has `Failed to initialize truststore` and the file. Correct or delete the Secret, and delete the pod `<release>-keycloak-0`.

An installation that has the CA in values of its own, such as `keycloak.extraVolumes`, needs the Secret before an upgrade that brings other values. Otherwise the users of the directory cannot log in after it.

Values that set `keycloak.extraVolumeMounts` or `keycloak.extraVolumes` replace the chart's lists, and with them the mount of this Secret. Copy the `truststore` entry of both lists from the chart's `values.yaml` into them. The chart refuses to render without the mount.

## Connecting AD or LDAP

Users, groups and members come from the directory, and OtterScale and Harbor only choose which group gets which access. The connection is made by hand in the Keycloak admin console, realm `otterscale`, **User federation**. It is not in the values, so an upgrade does not change it, except for **Remove invalid users during searches**, which a [CronJob](#groups-gone-from-the-directory) turns off.

First turn self-registration off (**Realm settings** > **Login** > **User registration**), or anyone who reaches the login page can make an account, and then list the users and groups.

Several of Keycloak's defaults let one failed read, or one change in Keycloak, take access away or give it to the wrong people. Set all of these:

| Setting | Value | Otherwise |
|---|---|---|
| Connection: **Connection URL** | Two servers, separated by a space | Nobody of the directory can log in while the only server is down |
| Connection: **Connection timeout** | `1000` (milliseconds) | When the first server is gone altogether, logins fail before Keycloak tries the second |
| Connection: **Bind DN** | An account that can only read | A mistake in the next two settings can change the directory |
| Connection: **Edit mode** | `READ_ONLY` | A change of a user in Keycloak changes the directory, and deleting the user there deletes the directory's account |
| Connection: **Remove invalid users during searches** | Off | One search that cannot find a user deletes the user's account and the access given to it |
| Connection: **Cache policy** | `MAX_LIFESPAN`, with 5 minutes for example | People keep the access of a group for a long time after they left it, also when they log in again |
| Connection: **Periodic changed users sync** or **Periodic full sync** | On, every 10 minutes for example | New groups of the directory cannot be chosen |
| Group mapper: **Mode** | `READ_ONLY` | A change of a group's members in Keycloak can change the directory, even with a read-only connection |
| Group mapper: **LDAP Groups DN** and **LDAP Filter** | Only the groups that OtterScale needs | Every group goes into its members' tokens, and [too many of them](#the-groups-claim) break requests. Everyone who logs in also sees the names of all groups |
| Group mapper: **Group Name LDAP Attribute** | `objectGUID` for AD, `entryUUID` for OpenLDAP | Groups of the same name become one, see [Groups gone from the directory](#groups-gone-from-the-directory) |
| Group mapper: **Mapped Group Attributes** | `sAMAccountName,distinguishedName` for AD, `cn,entryDN` for OpenLDAP | The dashboard has no name to show for the group, and neither the CronJob nor the [plugin](#changing-a-group-of-a-directory) can tell which groups are the directory's |
| Group mapper: **Groups Path** | `/` | Renaming or moving the group that they are in gives all of them new IDs, and all access given to them is lost |
| Group mapper: **Drop non-existing groups during sync** | Off | One sync that cannot read the groups deletes them, and with them the access given to them. It deletes the Harbor admin group too |
| Group mapper: **Preserve Group Inheritance** | Off | The sync fails when one group is in two others |
| Group mapper: **User Groups Retrieve Strategy** | `LOAD_GROUPS_BY_MEMBER_ATTRIBUTE_RECURSIVELY` for AD, `LOAD_GROUPS_BY_MEMBER_ATTRIBUTE` for OpenLDAP | With AD, members of a group in another group do not get the access of the outer one. With OpenLDAP, nobody gets any |

When someone leaves, disable or delete the account in the directory, remove the person from the workspaces, and delete the account in Keycloak. The setting that keeps the accounts of users whom a search cannot find keeps this one too. It cannot log in, but nobody else can use its user name or email until it is deleted.

## Keycloak setup job

Keycloak imports `files/keycloak-realm.json` only when the realm does not exist yet, so a realm created by an earlier version of this chart does not get later changes to that file. With `keycloak.enabled`, a Job (`<release>-keycloak-setup`) runs after every install and upgrade and brings the realm to the settings below, which `files/keycloak-realm.json` gives a new realm:

- The roles claim (`resource_access.<dashboard client>.roles`, mapper `roles-mapper` of the dashboard client) takes only the dashboard client's roles.
- A `group-claim-mapper` on the dashboard client, and with `harbor.enabled` on the Harbor client too, writes the claim `groups`: the ID of each Keycloak group the user is in, the IDs of the groups that these are in, and the roles the user has of the dashboard client. A group ID stays the same when the group gets another name. The cluster and Harbor give access to a group by its ID. See [The groups claim](#the-groups-claim).
- The dashboard client has the default client scope `kc-admin-api`. Keycloak 26.8.2 refuses every Admin API request of a client without it, so the dashboard lists no users. Its upgrade to 26.8.2 makes the scope in every realm, but gives it only to Keycloak's own admin clients. An optional client scope reaches a token only when the request asks for it, so where the client has `kc-admin-api` as an optional one, the Job takes it out of the optional client scopes and adds it to the default ones.
- With `harbor.enabled`:
  - A `harbor-roles-mapper` on the dashboard client writes the dashboard client's roles to the claim `groups` of the access token and userinfo, and one on the Harbor client writes them to the ID token too. Harbor reads its groups from that claim. These two mappers are Keycloak's own, so Harbor admins keep their role where the `group-claim-mapper` does not work.
  - The dashboard client has a role named after `harborOIDC.adminGroup` (`harbor_admin` by default), and the top-level group of that name holds it. Holders of that role are Harbor admins.
  - The Harbor client has no `groups-mapper`, which an earlier chart gave it. That mapper wrote the names of Keycloak groups to the same claim. The Job removes it last.

The Job makes these settings in an order in which Harbor admins hold their role wherever it stops, and the next run goes on from there. It checks each setting first and changes only what differs, so it changes nothing on a realm that already has them. It leaves everything else alone. It removes only two things: that `groups-mapper`, and `kc-admin-api` from a client's optional client scopes when it moves it to the default ones. It uses Keycloak's own image, and needs Keycloak 26.8.2 or later, which `keycloak.image.tag` sets by default: an earlier Keycloak has no `kc-admin-api` client scope. When the Job finds none, it waits for up to `keycloakSetup.waitSeconds`, because an upgrade may still be starting the Keycloak that makes it, and fails after that.

The Job logs in as a client of the realm made for it, `otterscale-keycloak-setup`, with the secret in the Secret `<release>-keycloak-setup-client-secret` (key `client-secret`). The chart generates that secret when it first makes the Secret, and keeps it after that. Helm does not delete the Secret: it stays through a rollback to a chart version without it, through turning `keycloakSetup.enabled` off, and after an uninstall, so that the secret keeps matching the client in Keycloak. Delete it by hand after an uninstall when the Keycloak is gone too. The client has a service account only, and needs:

- these roles of `realm-management`: `manage-clients` to find the clients and add the role, `manage-users` to find or add the group and to delete [groups gone from the directory](#groups-gone-from-the-directory), both to give the group the role, and `manage-realm` to add or change mappers and to turn off [**Remove invalid users during searches**](#groups-gone-from-the-directory);
- the default client scope `kc-admin-api`, without which Keycloak 26.8.2 refuses the client's every Admin API request.

Keycloak offers two ways to narrow this, and the chart uses neither. Letting client admins change mappers without `manage-realm` takes a realm setting, the mapper types client admins may change, and that setting holds for every client admin of the realm. Fine-grained admin permissions cannot limit adding groups to the one group the Job adds, and a holder of `manage-realm` can widen its own permissions again.

A new realm has this client. When the client cannot log in or lacks any of these, as on the first upgrade from a chart without it, or after someone changed its secret or roles, the Job logs in once as Keycloak's admin with the password from install (`KC_BOOTSTRAP_ADMIN_USERNAME` from the ConfigMap `<release>-keycloak-env`, `KC_BOOTSTRAP_ADMIN_PASSWORD` from the Secret `<release>-keycloak-admin`). It then makes the client or brings it back to the above, with the secret from its Secret, and goes on as the client. Its log says which way it went. Once the client works, a later change of the admin password does not matter to the Job. It never prints a secret or password.

The Job stays until the next install or upgrade, and its log (see below) shows what it changed.

### The groups claim

The type of the mapper `group-claim-mapper` is a plugin, `otterscale-group-claim-mapper.jar`. An init container of Keycloak (`keycloak.extraInitContainers`) copies it from the image `ghcr.io/otterscale/keycloakify`, 1.3.0 or later, to `/opt/keycloak/providers`. The chart refuses to render when values of your own drop the copy or its mount.

The same plugin refuses [changes of a directory's group](#changing-a-group-of-a-directory) in Keycloak.

Its mapper runs after all other mappers and replaces what they wrote to the claim. It does not touch the ID token of the dashboard client, nor the tokens of clients that you add. A server up to v1.6.2 takes the names in them as groups, also while the plugin runs. A later one reads no groups from them.

Remove every mapper of your own that writes names of groups to `groups`. While Keycloak runs without the plugin, those names count in the other tokens too: members of a group named like the Harbor admin group become Harbor admins, and members of one named like another group's ID get that group's access. The Job leaves such mappers alone and logs their names.

Without the plugin, users can log in and Harbor admins keep their role, but nobody has the access given to a group by its ID. The Job then waits for up to `keycloakSetup.waitSeconds`, because an upgrade may still be starting the Keycloak that has the plugin, and fails after that.

Each group adds about 52 bytes to a token. Keep users in at most 100 groups, counting the groups that these are in, or web servers may refuse their requests for being too large.

### Groups gone from the directory

Keycloak's group sync can delete the groups that an AD or LDAP server no longer has, but leave that off (**Drop non-existing groups during sync** of the group mapper). [Connecting AD or LDAP](#connecting-ad-or-ldap) says why. The CronJob `<release>-keycloak-group-cleanup` deletes such groups instead, once 30 days have passed since the first run that missed them, and no run has found them since. Days on which it could not read the server count too.

**Group Name LDAP Attribute** of the group mapper must be an identifier that the server never gives to another group: `objectGUID` for AD, `entryUUID` for OpenLDAP. Keycloak knows a group by that value alone. With `cn`, Keycloak's default:

- A group that is deleted and made again under the same name gets the access of the old one.
- Groups of the same name in two places become one, and the members of each get the access of both.
- A group named after the Harbor admin group (`harbor_admin` by default) becomes one with Keycloak's own, and its members become Harbor admins.

The CronJob accepts only these two attributes. It deletes no group because of a mapper that goes by any other one, and logs the mapper and the attribute. When the realm also has a mapper that goes by one of these two, the CronJob syncs the groups of both, so that it takes none for gone while a server has it.

After a change from `cn`, Keycloak makes the groups again under their new names, without the access of the old ones. Give it to them again, and delete the old groups by hand, but not the Harbor admin group. The CronJob never deletes the old groups. It marks them as below, but only those that have the attributes in **Mapped Group Attributes**. After a change from an identifier to `cn`, the groups named by the identifier are no longer in use either. The CronJob deletes them after 30 days when another mapper goes by an identifier and brings the same attributes. Otherwise, [delete them by hand](#changing-a-group-of-a-directory).

Turn **Preserve Group Inheritance** of the group mapper off, and keep its **Groups Path** at `/`. The CronJob reads only the top level of Keycloak's groups, so it never marks or deletes a group inside another one. When one of the two was set differently before, Keycloak makes the groups that were inside another one again at the top level, with new IDs and without the access of the old ones. Give it to them again, then [delete the old groups by hand](#changing-a-group-of-a-directory).

The CronJob runs once a day, as the setup client:

- The first run that misses a group sets the group's attribute `missing-since` to that day, such as `2026-12-28` (UTC). The dashboard reads it. When the group is back, the next run removes the attribute.
- A run changes no group when it cannot tell which ones are gone: when the server did not sync, when any of its groups failed to sync, or when it synced no group. With several servers, this holds for each of them, also for one whose mapper goes by another attribute, and a group is gone only when none of them has it. The log says why such a run changed no group.
- When every group mapper goes by an identifier, a group with a server's attributes but another kind of name gets the attribute `missing-since` too, with the value `renamed`. The CronJob never deletes such a group. [Changing a group of a directory](#changing-a-group-of-a-directory) says where such groups come from, and what to do with them. The Harbor admin group gets the mark where a mapper with `cn` once joined a directory's group to it: keep its name as it is. The attribute goes away when the group has its old name again.
- It deletes a group only when the group is at the top level, has an `objectGUID` or `entryUUID` as its name, and has every attribute in **Mapped Group Attributes** of a group mapper that goes by one of these two, such as `sAMAccountName,distinguishedName` for AD. Apart from the mark `renamed`, it leaves all others alone. It leaves the groups of a mapper without attributes in that field alone too, and the log says so.
- Its log counts the groups that it does not watch, names the first few, and says why: they are not at the top level, lack one of those attributes, or have another kind of name.
- It does not delete a group that has subgroups, and logs that it left the group.

On each run, also one that changes no group, it turns off **Remove invalid users during searches** of every LDAP connection that has it on, and logs that. It is on by default in Keycloak, which then deletes the account of a user whom one search cannot find, such as while the server has a problem. The user gets a new account later, without the access given to the old one. With the setting off, Keycloak keeps the account, and the user cannot log in until the server has the user again. The run changes nothing else of the connection.

It never connects to the AD or LDAP server itself. While it runs, the realm has a second group mapper and a top-level group, both named `otterscale-group-check`, where Keycloak syncs the current groups for it to compare. It removes both at the end, and the next run removes what a stopped run left. When a sync does not end in time, the run leaves the group to the next run too, because Keycloak may still be syncing, and without the group it would sync into the top level. At the moment that the run removes the group, a login may fail with an error. The next try works. Let the CronJob run when few people log in. When Keycloak does not answer it, the run fails within an hour, and its log has the step. When Keycloak refuses the client, the setup Job of the next upgrade repairs it, as [Keycloak setup job](#keycloak-setup-job) says.

To run it now, and read what it did (Kubernetes allows a CronJob 52 characters, so the chart cuts a longer name: `kubectl -n <namespace> get cronjob` shows it):

```sh
kubectl -n <namespace> create job group-cleanup-now --from=cronjob/<release>-keycloak-group-cleanup
kubectl -n <namespace> logs -f job/group-cleanup-now
```

The Job stays for up to 3 days: the CronJob counts it among the runs it keeps, the last failed one and the last three that succeeded. To run it again before that, delete it first: `kubectl -n <namespace> delete job group-cleanup-now`.

`keycloakSetup.groupCleanup.enabled: false` turns it off, and `keycloakSetup.groupCleanup.schedule` sets the time. Turning off the setup Job turns it off too.

### Changing a group of a directory

Rename, move or delete a group of AD or LDAP there, and add its members there. In Keycloak, the [plugin](#the-groups-claim) refuses all of this for the groups of the directory, and the error names the group. It also refuses to move another group into one of these, or to add a member to a group inside it, as the members of such a group get its access too. Nor can one of these, or a group inside it, become a default group, as every new user would get its access. Such a change would not reach the directory. After a rename, a move or a delete, Keycloak would make the group again with another ID, and its members would lose the access given to it.

One that was a default group before stays one, and every new user still joins it. Remove it under **Realm settings** > **User registration** > **Default groups**, best before the upgrade. Then reload the page in the browser, as the admin console otherwise sends the old default groups with the next change of the realm: the plugin refuses that, and without the plugin the group is back. Users who have joined keep the access, also when the directory later takes them out of the group. To end that, note the group's roles, move the groups inside it that were made in Keycloak out of it, and delete it. The plugin refuses this too without `missing-since`. The next sync makes the group again, with a new ID and only the directory's members. Give it its access again.

The plugin knows these groups by their name, an `objectGUID` or `entryUUID`, and by their attribute `distinguishedName` or `entryDN`, spelled exactly like this. Set both fields of the group mapper as [Connecting AD or LDAP](#connecting-ad-or-ldap) says.

It lets a group be deleted that has the attribute `missing-since`. The CronJob does not mark every group that Keycloak no longer uses:

- It never marks a group inside another one.
- It marks the groups of a directory that is no longer connected, or whose group mapper no longer goes by an identifier, only when another group mapper goes by an identifier and brings the same attributes. It then deletes them after 30 days.

To delete such a group by hand, add the attribute to it first, with any value, and to every group of a directory inside it. The error also says to delete the group in the directory. Do not do that while someone there still uses it.

When the Harbor admin group has the mark `renamed`, leave it as it is: keep its name, do not delete it, and never give its access to a directory's group.

Any other group with this mark has the attributes of a directory's group, but no identifier as its name, and the directory no longer updates it. Someone renamed it while Keycloak ran without the plugin, or while **Mapped Group Attributes** had neither `distinguishedName` nor `entryDN`. Or a group mapper named groups by another attribute before. Ask who manages the directory which group should have its access now. The DN in its attributes is an old one, which another group can have by now. Give the access to that group, then delete the marked one.

In the same two cases, without the plugin or without the DN attribute, someone can also move a directory's group into another group, or add members to it. The CronJob marks neither:

- Give the access of a moved group to the one at the top level, then delete the moved one as above.
- Members who were added in Keycloak keep the access. Remove them from the group in Keycloak. For a user of AD, this fails with `Failed to fetch results from the LDAP`. Delete that user in Keycloak instead, and ask the person to log in again. First make sure that **Edit mode** of the connection is `READ_ONLY`, or this deletes the user in AD too. This gives them a new user ID, so give them again what was given to them alone.

### When it fails

Helm waits for the Job, and the install or upgrade fails when the Job fails. Helm, and tools that run it, report only that the Job failed; the reason is in the Job's log. Its last lines name the step that failed and why:

```sh
kubectl -n <namespace> logs job/<release>-keycloak-setup
# release otterscale in otterscale-system:
kubectl -n otterscale-system logs job/otterscale-keycloak-setup
```

The usual reasons:

- **Keycloak is not ready** within `keycloakSetup.waitSeconds` (600 by default). The log says whether it did not answer, or answered with an error, whose reason is in Keycloak's own log. A plugin that was built for another Keycloak version may keep Keycloak from starting: use the `keycloak.image.tag` and the `keycloakify` image of the same chart version. A Keycloak that starts is no proof that the two match, and the Job does not check it. The Job waits for Keycloak, and tries again when Keycloak stops answering mid-run, as it does while an upgrade replaces its pod. Once it found no client scope `kc-admin-api` or no plugin, as when a Keycloak from before the upgrade still answers, it goes on trying until `waitSeconds` have passed. Otherwise it tries three times. The Job may run up to `waitSeconds` + 300 seconds (its `activeDeadlineSeconds`), 15 minutes by default. Give Helm a `--timeout` longer than that, or Helm gives up first and reports only a timeout: Helm's default, 5m, is shorter than the default `waitSeconds`.
- **Keycloak takes a request and does not answer it.** The Job gives each request 60 seconds, and stops by itself a minute before its `activeDeadlineSeconds`, so that its log has the step. When the log says that the job's own time ran out, all the steps together took too long, as when Keycloak was ready late. Upgrade again once Keycloak is ready. A Job that reaches its `activeDeadlineSeconds` anyway, such as when its image takes long to pull, loses its log, since Kubernetes deletes the pod. `kubectl -n <namespace> describe job <release>-keycloak-setup` then shows `DeadlineExceeded`.
- **The client is not ready, and the admin cannot log in.** Keycloak takes `KC_BOOTSTRAP_ADMIN_PASSWORD` only when it first creates the admin user, so the admin login fails once that user's password was changed in Keycloak. The Job needs it only while the client cannot log in or lacks a role or the client scope, as on the first upgrade from a chart without the client. The log then prints the steps of [Making the setup client by hand](#making-the-setup-client-by-hand) before the reason.
- **The realm or a client is missing.** For example, Harbor was turned on after the realm was created, so the realm has no Harbor client.
- **A mapper of the same name is of another type.** The Job does not change the type of a mapper it did not create. Rename or remove that mapper.
- **The realm has no client scope `kc-admin-api`**, which Keycloak 26.8.2 makes in every realm. First see that every Keycloak pod is up to date and ready, with the command in the log: with several `keycloak.replicas`, the old ones answer while a new one cannot start. Then see that `keycloak.image.tag` is 26.8.2 or later.
- **Keycloak runs without the plugin** of [the groups claim](#the-groups-claim). First see that every Keycloak pod is up to date and ready, with the first command in the log: with several `keycloak.replicas`, the old ones answer while a new one cannot start. Then see whether the file is there, with the last command in the log. For a file that holds no plugin, Keycloak's own log says nothing.
- **Adding mapper `group-claim-mapper` fails** with `Resource not found for url`, although the client is there, or a step fails with `HTTP 401 Unauthorized`: a Keycloak from before the upgrade answered. That can happen with several `keycloak.replicas`, while they restart one after another. Upgrade again once every Keycloak pod is up to date and ready.

After fixing the cause, run the upgrade again.

### Making the setup client by hand

<!-- keycloak-setup-manual-steps:begin -->
If the tool you upgrade with asks to roll back first, roll back before anything else: a rollback to a revision that has the client's Secret puts back the secret that revision had, undoing step A.4. Then make the client `otterscale-keycloak-setup` of the realm `otterscale` one of these two ways, and run the upgrade again.

The log that prints these steps says what these stand for:

- `<namespace>` and `<release>`: the release's namespace and name.
- `<keycloak>`: Keycloak's name in the release, `<release>-keycloak`, or `<release>` when that has `keycloak` in it already.
- `<console>`: Keycloak's admin console, `externalURL` followed by `keycloak.http.relativePath` (`/auth` by default) and `/admin/`.

**A. In the Keycloak admin console**, at `<console>master/console/` as an admin of the master realm, then in the realm `otterscale`; or at `<console>otterscale/console/` as an admin of that realm with the role `realm-admin`:

1. **Clients** > **Create client**: **Client ID** `otterscale-keycloak-setup`, **Next**. Turn **Client authentication** and **Service account roles** on, and every other flow off. **Next**, **Save**. If the client exists already, open it and check these instead.
2. In the client, **Client scopes** > **Add client scope**: check `kc-admin-api`, **Add** > **Default**.
3. **Service account roles** > **Assign role** > **Client roles**: check `manage-clients`, `manage-realm` and `manage-users` of `realm-management`, **Assign**.
4. **Credentials**: copy the **Client Secret**, and put it in the chart's Secret:

   ```sh
   kubectl -n <namespace> patch secret <keycloak>-setup-client-secret -p '{"stringData":{"client-secret":"<client secret>"}}'
   ```

**B. With Keycloak's recovery command**, when no one can log in to the admin console. It makes a temporary admin user of the master realm, and only works while Keycloak is stopped: from step 3 to step 5, no one can log in to OtterScale or Harbor.

1. Copy Keycloak's pod, with its database settings, to run the command in:

   ```sh
   kubectl -n <namespace> debug <keycloak>-0 --copy-to=keycloak-recovery --container=keycloak --profile=restricted -- sleep infinity
   ```

2. Note how many replicas Keycloak has (1 by default), to start as many again in step 5:

   ```sh
   kubectl -n <namespace> get statefulset <keycloak> -o jsonpath='{.spec.replicas}{"\n"}'
   ```

3. Stop Keycloak, and wait for its pods to end. When they are gone already, `kubectl wait` may say `no matching resources found` and fail; that counts as done too.

   ```sh
   kubectl -n <namespace> scale statefulset <keycloak> --replicas=0
   kubectl -n <namespace> wait pod -l app.kubernetes.io/name=keycloak,app.kubernetes.io/instance=<release> --for=delete --timeout=5m
   ```

4. Make the temporary admin `temp-admin`. The command asks for its password twice:

   ```sh
   kubectl -n <namespace> exec -it keycloak-recovery -- /opt/keycloak/bin/kc.sh bootstrap-admin user --username temp-admin
   ```

5. Remove the copy, and start Keycloak again with the replicas of step 2:

   ```sh
   kubectl -n <namespace> delete pod keycloak-recovery
   kubectl -n <namespace> scale statefulset <keycloak> --replicas=<replicas of step 2>
   kubectl -n <namespace> rollout status statefulset <keycloak> --timeout=10m
   ```

6. Log in at `<console>master/console/` as `temp-admin`, and make the client as in A.
7. Delete `temp-admin`: in the master realm, **Users** > `temp-admin` > **Action** > **Delete**, and **Delete** again to confirm.
<!-- keycloak-setup-manual-steps:end -->

### Turning it off

Set `keycloakSetup.enabled: false` for a Keycloak you manage yourself, and make the settings above by hand. In the Keycloak admin console, realm `otterscale`:

1. **Clients** > the dashboard client (`otterscale-dashboard`) > **Client scopes** > `otterscale-dashboard-dedicated` > `roles-mapper`: set **Client ID** to the dashboard client, and save.
2. In the same client, **Client scopes** > **Add client scope**: check `kc-admin-api`, **Add** > **Default**.
3. In the dashboard client's dedicated scope, **Add mapper** > **By configuration** > **Group IDs and Client Roles**: name `group-claim-mapper`, **Token Claim Name** `groups`, **Role client** the dashboard client, **Excluded group** `otterscale-group-check`, **Add to access token**, **Add to userinfo** and **Add to token introspection** on, **Add to ID token** and **Add to lightweight access token** off. A Keycloak that this chart does not install needs [the plugin](#the-groups-claim) first.

With Harbor, also, in this order, which keeps Harbor admins in their role:

4. **Clients** > the dashboard client > **Roles** > **Create role**: the value of `harborOIDC.adminGroup`.
5. **Groups** > the group of that name > **Role mapping** > **Assign role** > **Client roles**: the role of step 4.
6. In the dashboard client's dedicated scope, **Add mapper** > **By configuration** > **User Client Role**: name `harbor-roles-mapper`, **Client ID** the dashboard client, **Token Claim Name** `groups`, **Claim JSON Type** `String`, **Multivalued** on, **Add to access token**, **Add to userinfo** and **Add to token introspection** on, **Add to ID token** and **Add to lightweight access token** off.
7. **Clients** > the Harbor client (`otterscale-harbor`) > **Client scopes** > `otterscale-harbor-dedicated`: add the same two mappers, but with **Add to ID token** on too.
8. On a realm from an earlier chart, in the Harbor client's dedicated scope: delete `groups-mapper`.

`files/keycloak-realm.json` has the exact values.

Without the Job, the chart neither puts the client `otterscale-keycloak-setup` in a new realm nor makes its Secret. Where the Job ran before, the realm keeps the client, which holds `manage-realm`, and the cluster keeps its Secret `<release>-keycloak-setup-client-secret`: delete the client in **Clients**, and then the Secret, if nothing else uses them.

### What changes on an existing install

The first run on a realm from an earlier chart adds the client `otterscale-keycloak-setup` (see above), and changes what users get:

- The roles claim loses the roles of other clients, such as `account`'s default roles (`manage-account`, `view-profile` and others). The server turns that claim into cluster groups, so `oidc:manage-account` and the like go away, and a role named `admin` under another client no longer makes its holders platform admins. Bindings made to those groups stop working.
- The `groups` claim has the IDs of Keycloak groups and the dashboard client's roles instead of the names of Keycloak groups. A Keycloak group that someone added to a Harbor project by its name gives nothing there anymore. In the project of a Workspace, add the group to the Workspace: tenant-operator removes every other group from that project. Only in other projects, add it again in Harbor, by its ID.
- The members of the groups inside the top-level Harbor admin group become Harbor admins, because Keycloak gives them the role of that group. Before the upgrade, move a group whose members should not be Harbor admins out of it.
- Of the groups with the name of the Harbor admin group (`harbor_admin` by default), only the top-level one keeps its members Harbor admins. The earlier chart went by a group's name alone, so the members of a group of that name inside another one, such as `/team/harbor_admin`, were Harbor admins too, and are not after the upgrade. For those who should stay Harbor admins, give their group the role before the upgrade: add a role with the value of `harborOIDC.adminGroup` under **Clients** > the dashboard client (`otterscale-dashboard`) > **Roles** > **Create role**, and give it to the group under **Groups** > the group > **Role mapping** > **Assign role** > **Client roles**. The Job's log names these groups with their paths. After the upgrade, giving the role works too, from the members' next login to Harbor.
- Bindings in a cluster to `oidc:<name of a Keycloak group>` stop working. They worked only where someone had added a mapper that writes group names to the dashboard client. See [Bindings to the name of a group](#bindings-to-the-name-of-a-group), before the upgrade.
- Members of the Harbor admin group are Harbor admins also when they use Harbor through the dashboard. Before, they were Harbor admins only when they logged in to Harbor directly.
- The dashboard client gets the default client scope `kc-admin-api`, if it lacks it, as on a realm from before Keycloak 26.8.2, or has it as an optional one. Without it, Keycloak 26.8.2 lets the dashboard list no users in workspace members, cluster role bindings and cluster import.
- Where the realm has an AD or LDAP server whose group mapper names groups by `objectGUID` or `entryUUID`, a CronJob deletes its groups that have been missing for 30 days. It deletes none because of any other mapper, such as one with `cn`, Keycloak's default. See [Groups gone from the directory](#groups-gone-from-the-directory).

Users get the new claims at their next token, within the access token lifespan (5 minutes by default). Harbor reads its OIDC settings only at startup; the upgrade restarts harbor-core.

### Bindings to the name of a group

A binding to `oidc:<client role>` keeps working, where the role is one of the dashboard client. So give the group a role of the same name before the upgrade, and the binding works before, during and after it, and after a rollback too:

1. List the bindings to such names, in each cluster. Take only those that you made for a Keycloak group, and leave out those for the holders of a client role, such as `oidc:admin`. Leave out a group that has the role of its name already. Where the role exists but the group does not have it, skip step 2:

   ```sh
   kubectl get clusterrolebindings,rolebindings -A -o json | jq -r '.items[] | . as $b | .subjects[]?
     | select(.kind == "Group" and (.name | startswith("oidc:"))) | "\($b.kind) \($b.metadata.namespace // "-") \($b.metadata.name) \(.name)"'
   ```

2. In the Keycloak admin console, realm `otterscale`: **Clients** > the dashboard client (`otterscale-dashboard`) > **Roles** > **Create role**. The name is what follows `oidc:`, with a leading `/` if it has one: `/ops` for `oidc:/ops`.
3. **Groups** > the group > **Role mapping** > **Assign role** > **Client roles**: that role.
4. Upgrade.

The members of the groups inside that group get the access too. Never do this for a group named `admin` or like the Harbor admin group (`harbor_admin` by default): a role of that name makes all its members admins.

### Rolling back

A rollback needs no step in Keycloak. The settings of the Job stay in the realm, and Harbor's `groups` claim still has the role that makes its holders Harbor admins. Keycloak runs without [the plugin](#the-groups-claim) again, so access given to a group by its ID stops working until the next upgrade, and nothing refuses [changes of a directory's group](#changing-a-group-of-a-directory).

What someone gave to a Keycloak group by its name in a Harbor project does not come back, because the claim no longer has the names of groups.
