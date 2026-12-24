import { SiteLayout } from '../SiteLayout'

export function Privacy() {
  return (
    <SiteLayout>
      <article className="h-doc">
        <h1>Privacy</h1>
        <p className="h-lead">Short version: we keep as little as possible, encrypted, for 7 days (30 if you sign in).</p>

        <h2>What EasyMigrate stores</h2>
        <ul>
          <li>
            The results of your scan and the choices you make: the configuration of the AWS resources
            in the region you scanned (names, sizes, network settings, tags), and the generated report
            and Terraform.
          </li>
          <li>Your AWS account number, the region, and the name (ARN) of the role you created.</li>
          <li>
            If you sign in: your email address and name from Google or GitHub, and which of them you used.
            We never see your Google or GitHub password.
          </li>
          <li>A random secret code for the role (the external ID) and a session cookie.</li>
          <li>
            If you choose to move things: your Google Cloud project ID, region, and the name of the
            access account made for your session. Database passwords you enter are kept (encrypted) only
            until the resources are created, then deleted.
          </li>
        </ul>
        <p>
          If you scan Render: your API key is used for that one scan and never saved. A read-only key
          can see your environment variable values; we keep the names and discard the values as they
          arrive. We never receive or store AWS passwords or access keys. The role gives EasyMigrate
          temporary, read-only credentials for each scan; they are used in memory and never saved.
          We never read your data: no database contents, disk contents or bucket files.
        </p>

        <h2>If you let EasyMigrate create things in Google Cloud</h2>
        <p>
          EasyMigrate gets a one-hour access token for the private account made for your session, and
          only for the project you granted. It creates a small storage bucket in that project to keep a
          record of what it built, which is how the Delete button knows what to remove. That bucket and
          everything created stay in <em>your</em> Google Cloud project, under your billing; deleting your
          data here does not delete them (use the Delete button first). Deleting your data removes the
          access account.
        </p>

        <h2>How it's protected</h2>
        <p>
          Scan results are encrypted before they are stored. Only your browser's session cookie can
          open your session. The connection is always HTTPS.
        </p>

        <h2>How long</h2>
        <p>
          Without an account, everything is deleted automatically 7 days after your last visit. If you
          sign in, your migrations are kept for 30 days after you last open them. Click{' '}
          <strong>Delete my data</strong> in the app to delete a migration immediately, or{' '}
          <strong>Delete my account</strong> in the account menu to delete your account and every
          migration in it.
        </p>

        <h2>A record of actions</h2>
        <p>
          We keep a log of what happens (signing in and out, connecting AWS or Google Cloud, scans,
          downloads, and each step of moving things to Google Cloud) with the time and a scrambled form of
          your network address, so we can investigate problems and misuse, and see which kinds of
          services get scanned (their names, such as "ec2" or "rds", never their contents). It holds no scan contents,
          passwords or keys. Records of scans and Google Cloud changes are tied to your account when you
          are signed in.
        </p>

        <h2>Removing EasyMigrate's access to AWS</h2>
        <p>
          In the AWS console, open CloudFormation, select the <code>EasyMigrateReadOnly-…</code> stack
          and click Delete. This removes the role; EasyMigrate can no longer read anything.
        </p>

        <h2>Cookies and tracking</h2>
        <p>
          One cookie keeps your session, and a second keeps you signed in if you sign in. No advertising
          or third-party trackers or analytics services. EasyMigrate counts its own page visits (which
          page, the site that linked to it if any, and a scrambled form of your network address), so its
          owner can see how the site is used and how far people get.
        </p>
      </article>
    </SiteLayout>
  )
}
