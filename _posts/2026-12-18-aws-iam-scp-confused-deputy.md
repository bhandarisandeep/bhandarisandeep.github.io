---
layout: post
title: "AWS IAM for Security Engineers: Policies, SCPs, Where Everything Lives, and the Confused Deputy"
date: 2026-12-18 10:00:00 +0530
tags: [aws, iam, scp, cloud-security, confused-deputy, security]
image: /assets/img/card-aws-iam.svg
excerpt: "Users, groups, roles and every policy type; how AWS decides allow vs deny; where SCPs actually live (not in IAM); where to find each piece in the console; and the confused deputy problem with ExternalId, written as interview-ready caveats."
---

Cloud IAM questions show up in nearly every security interview, and the
traps are the details: where a policy lives, which one wins, what an SCP can't
do. This post collects those details as caveats. It's a living post; I'll keep
adding to it as I go deeper (permission boundaries, privilege escalation paths,
IRSA, Identity Center).

## The building blocks

| Principal | What it is | Caveats |
|---|---|---|
| **Root user** | The account's original email login | Can't be restricted by IAM policies (SCPs *do* restrict a member account's root). Lock it away with MFA; don't create access keys for it. |
| **IAM user** | A long-lived identity with a password and/or access keys | Long-lived keys are the most common leak. Prefer SSO (Identity Center) for humans and roles for workloads. |
| **IAM group** | A collection of users that share policies | **Not a principal**: you can't name a group in a resource or trust policy, and a group can't assume a role. Groups **can't be nested**. |
| **IAM role** | An identity with no long-term credentials; you *assume* it and get temporary credentials from STS | Has two policy sides: **permissions** (what it can do) and a **trust policy** (who can assume it). |

### Policy types

| Type | Attached to | Grants? | Notes |
|---|---|---|---|
| Identity-based (AWS managed / customer managed / inline) | User, group, role | Yes | Managed = standalone and reusable; inline = embedded in one identity and deleted with it. |
| Resource-based | Resource (S3 bucket, KMS key, SQS, Lambda, Secrets Manager…) | Yes | Has a `Principal` element. Enables cross-account access. |
| Trust policy | A role | Who may `sts:AssumeRole` | A resource-based policy where the "resource" is the role. |
| Permissions boundary | User or role | **No, only caps** | The maximum the identity's own policies can grant. |
| SCP / RCP | Organization root, OU or account | **No, only caps** | Set in AWS Organizations, not IAM. |
| Session policy | Passed when assuming a role | **No, only caps** | Narrows one session. |

**Caveat to say out loud:** "SCPs, permission boundaries and session policies
never grant anything. They only set the ceiling."

### Anatomy of a policy

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "ReadReports",
    "Effect": "Allow",
    "Action": ["s3:GetObject"],
    "Resource": "arn:aws:s3:::acme-reports/*",
    "Condition": { "Bool": { "aws:MultiFactorAuthPresent": "true" } }
  }]
}
```

`Effect`, `Action`, `Resource`, optional `Condition`, and in resource or trust
policies a `Principal`. Most real-world bugs come from wildcards: `"Action": "*"`,
`"Resource": "*"`, or `"Principal": "*"` without a restricting condition.

## How AWS decides: policy evaluation

![Simplified AWS policy evaluation flow](/assets/img/iam-policy-evaluation.svg)

1. **Default is deny** (implicit deny).
2. **An explicit `Deny` anywhere wins**, regardless of how many allows exist.
3. SCPs (and RCPs) must allow the action. They cap, they don't grant.
4. Within the account, an `Allow` in the **identity policy or the resource policy** is enough.
5. A permissions boundary and any session policy must also allow it.

**Cross-account caveat:** across accounts you need an allow on **both sides**:
the caller's identity policy *and* the target's resource or trust policy.

**Same-account exceptions:** a role's trust policy and a KMS key policy must
allow the access themselves; an identity policy alone isn't enough there.

Quick check: a user's policy allows `s3:GetObject`, but an SCP doesn't allow it
(or denies it). Result: **denied**. The SCP is the ceiling.

## SCPs: where they live and what they can't do

- **Location:** AWS Organizations → Policies → Service control policies, managed
  from the **management account**. Not in the IAM console. From a member account
  you never see them; you only feel them as `AccessDenied`, even as admin.
- **Attach to:** the organization root, an OU, or an account. **Never** to a
  user, group or role.
- **Do apply to:** every principal in member accounts, **including their root user**.
- **Do not apply to:** the **management account itself**, and **service-linked
  roles**. That's why you don't run workloads in the management account.
- **Never grant:** a principal still needs an identity or resource policy allow.
- **RCPs (resource control policies)** are the resource-side counterpart:
  organization-wide caps on what can be done *to* your resources, e.g. "no S3
  bucket may be accessed from outside the org".

Typical SCP guardrails: deny leaving the organization, deny disabling CloudTrail
or GuardDuty, restrict regions, require IMDSv2 on new instances.

```json
{
  "Effect": "Deny",
  "Action": "ec2:RunInstances",
  "Resource": "arn:aws:ec2:*:*:instance/*",
  "Condition": { "StringNotEquals": { "ec2:MetadataHttpTokens": "required" } }
}
```

## Where everything lives in the console

![Where IAM things live in the AWS console](/assets/img/aws-console-iam-map.svg)

| You want | Go to |
|---|---|
| Users, their keys and MFA | IAM → Users → user → *Security credentials* |
| A user's groups and attached policies | IAM → Users → user → *Permissions* / *Groups* |
| Groups and their policies | IAM → User groups → group → *Permissions* |
| A role's permissions | IAM → Roles → role → *Permissions* |
| **Who can assume a role** (trust policy, ExternalId) | IAM → Roles → role → **Trust relationships** |
| Managed policies | IAM → Policies (filter: AWS managed / customer managed) |
| Permissions boundary | On the user or role page |
| Federation (SAML / OIDC, e.g. GitHub Actions) | IAM → Identity providers |
| External and unused access findings | IAM → Access Analyzer |
| Old keys, users without MFA | IAM → Credential report |
| Whether a permission is ever used | *Last accessed* tab on a user, role or policy |
| **SCPs / RCPs, OUs** | **AWS Organizations** (management account) → Policies |
| Bucket policy | S3 → bucket → Permissions → Bucket policy |
| KMS key policy | KMS → key → Key policy |
| Lambda resource policy | Lambda → function → Configuration → Permissions |
| Workforce SSO (permission sets) | IAM Identity Center |
| Who did what | CloudTrail → Event history |

CLI equivalents worth knowing:

```bash
aws sts get-caller-identity                          # who am I right now?
aws iam list-attached-role-policies --role-name App
aws iam get-role --role-name App --query 'Role.AssumeRolePolicyDocument'
aws organizations list-policies --filter SERVICE_CONTROL_POLICY   # from the management account
aws iam simulate-principal-policy --policy-source-arn <arn> --action-names s3:GetObject
```

## The confused deputy

A **deputy** is a service with more authority that acts on other people's
requests. A **confused deputy** is tricked into using that authority for someone
who shouldn't have it. SSRF is one example; cross-account roles are the classic
AWS one.

![Confused deputy with cross-account roles, and the ExternalId fix](/assets/img/confused-deputy-externalid.svg)

1. A SaaS vendor ("LogVendor") reads customers' logs by assuming a role in each
   customer account. Each customer's role trusts LogVendor's AWS account.
2. An attacker signs up as a LogVendor customer and, instead of their own role
   ARN, enters the **victim's** role ARN. ARNs aren't secrets.
3. LogVendor assumes that role with its own authority. The victim's trust policy
   only checks "is the caller LogVendor?", so it succeeds.
4. The attacker sees the victim's logs in their dashboard.

**Caveat: the attacker never assumes anything.** They don't touch STS and they
don't take over any vendor role. They just fill in a form as a normal customer;
the vendor does the assuming with its own authority and hands over the result.

An everyday analogy: a courier company holds a key to your office so it can
drop off parcels. A dishonest customer calls and says "pick up the stuff from my
address", giving yours. The courier never checks that the address belongs to
that customer, opens your office with the key you gave it, and delivers your
things to them. The key was in the right hands; the key holder got fooled.

### Not the same as an over-permissive trust policy

These two get mixed up in interviews:

| | Over-permissive trust | Confused deputy |
|---|---|---|
| Trust policy | Too wide: `"Principal": {"AWS": "*"}`, or a whole account (`arn:aws:iam::123456789012:root`) | Correct: trusts only the vendor's account |
| Who assumes the role | The attacker (or any low-privilege principal in that account), directly | The vendor (deputy), on the attacker's behalf |
| Bug class | Privilege escalation / misconfiguration | Authorization check missing in the deputy |
| Fix | Name the exact role ARN as principal; never `*` without strict conditions | `sts:ExternalId` (third party) or `aws:SourceArn` / `aws:SourceAccount` (AWS service) |

One-liner: in the first case **the door is too wide**; in the confused deputy
**the door is right, but the doorkeeper gets fooled**.

### The fix: ExternalId

```json
{
  "Effect": "Allow",
  "Principal": { "AWS": "arn:aws:iam::111122223333:root" },
  "Action": "sts:AssumeRole",
  "Condition": { "StringEquals": { "sts:ExternalId": "lv-7f3a9c21-customer-42" } }
}
```

- The **vendor generates** a unique ExternalId per customer and binds it to that
  customer's account in its system. If customers could choose it, an attacker
  could simply enter the victim's ID.
- The attacker can still paste the victim's ARN, but LogVendor will send the
  *attacker's* ExternalId, and the victim's role refuses.
- ExternalId isn't a password; it's an anti-confusion token. Its job is to
  make sure the vendor acts on behalf of the right customer.

### The AWS-service form (cross-service confused deputy)

AWS services are deputies too: CloudTrail, Config, SNS and S3 events each work
for *every* AWS customer. If your resource policy names only the service
principal, it says *which service* may act but not *on whose behalf*.

The classic case is a CloudTrail log bucket:

```json
{
  "Effect": "Allow",
  "Principal": { "Service": "cloudtrail.amazonaws.com" },
  "Action": "s3:PutObject",
  "Resource": "arn:aws:s3:::acme-trail-logs/AWSLogs/444455556666/*"
}
```

Without a condition, someone in **another AWS account** can point their own
trail at your bucket. CloudTrail (the deputy) writes their logs into it, filling
your bucket with their data at your cost. Fix: pin the source.

```json
"Condition": {
  "StringEquals": { "aws:SourceAccount": "444455556666" },
  "ArnLike":      { "aws:SourceArn": "arn:aws:cloudtrail:us-east-1:444455556666:trail/org-trail" }
}
```

- `aws:SourceArn` is the tightest (one specific trail, topic or bucket);
  `aws:SourceAccount` is the minimum (any resource in your account).
- The same fix applies to SNS → SQS, S3 event → Lambda, Config → S3, and so on.
  AWS documents this as *cross-service confused deputy prevention*.

**Caveat: don't use EC2 as the example.** An EC2 instance reaches S3 with its
instance profile's **role credentials**, not as `ec2.amazonaws.com`. That service
principal only appears in a role's *trust policy*, saying EC2 may assume the
role. Good examples are services that act on your resource *themselves*:
CloudTrail or Config writing to S3, SNS delivering to SQS, S3 invoking Lambda.

### Two forms, two fixes

| Deputy | Example | Fix |
|---|---|---|
| Third-party vendor assuming a role | SaaS monitoring or log vendor | `sts:ExternalId` in the role's trust policy, generated by the vendor |
| AWS service acting on your resource | CloudTrail → S3, SNS → SQS, S3 → Lambda | `aws:SourceArn` / `aws:SourceAccount` in the resource policy |

## Caveats interviewers like

- **Groups aren't principals**: you can't trust a group or name it in a bucket policy.
- **Explicit deny always wins**; default is implicit deny.
- **SCPs live in Organizations**, cap but never grant, don't apply to the
  management account or service-linked roles, and do apply to member-account root.
- **Cross-account needs both sides** to allow.
- **The trust policy is a separate door** from the role's permissions. A role
  with harmless permissions but `"Principal": {"AWS": "*"}` in its trust policy
  (and no condition) can be assumed by anyone.
- **`iam:PassRole` is a privilege-escalation primitive.** With `PassRole` on an
  admin role plus `lambda:CreateFunction` (or `ec2:RunInstances`), a low-privilege
  user runs code as admin. Others to know: `iam:CreatePolicyVersion`,
  `iam:AttachUserPolicy`, `iam:PutUserPolicy`, `iam:UpdateAssumeRolePolicy`.
- **Prefer roles and short-lived credentials** (Identity Center for people,
  IRSA / workload identity federation for workloads) over IAM users with keys.
- **Use Access Analyzer and "last accessed" data** to trim permissions to what
  is actually used.
