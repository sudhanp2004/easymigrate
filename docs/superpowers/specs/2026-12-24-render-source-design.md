# Render as a source (Render → Google Cloud)

**Why:** first of four routes asked for (Render/Vercel → AWS/GCP). Render → GCP is the closest match
and needs no new destination.

**Goals:** scan a Render workspace read-only, show the differences, download working Terraform.
**Non-goals (now):** copying data; building images for the visitor; creating the resources from the
hosted site; Vercel; AWS as a destination.

## Approaches
1. **Own IR kinds (`app_service`, `app_database`, `app_cache`) with their own rules and generator.**
   Chosen: the wording and choices fit an app platform, and Vercel can reuse the kinds.
2. Reuse the EC2/RDS kinds. Less code, but every rule talks about AZs, subnets and RDS classes.
3. Compute Engine VMs instead of Cloud Run. Closer to disks, much more for the user to run.

## Decisions (made for Sudhan, who asked to go straight ahead)
- **The API key is used once, in memory.** Render has no role to assume; scoped Read only keys exist.
  Scanning again means pasting it again.
- **Environment values are dropped on arrival.** Only names are kept, and which scanned database or
  cache a value addressed, so the new connection string can be wired up.
- Defaults keep today's behaviour (always on, no smaller size); suspended services are left out.
- Private services accept only signed calls by default, never the public.
- The hosted "Move it for me" is refused for Render: Cloud Run needs an image that does not exist yet.
- Regions merge into one: the region most of the workspace runs in.

## Next
Vercel → GCP (reusing these kinds), then AWS as a destination.
