# Website and GitHub Pages

Official pages read on 2026-12-26. Read them again before you rely on a limit or a settings path.

## Choose the smallest site

1. A README that answers what, for whom, how to install and how to use it may be enough. Say so when it is.
2. Documentation that already exists in the repository: publish it from a branch, from the root or `/docs`.
3. An existing generator, or a build with steps of its own: publish with an Actions workflow.

A Pages site is public even when its repository is private. List what would be published and get the owner's
approval before turning Pages on.

## Set it up

Changing the publishing source is a repository setting, so it needs the owner's approval. Give the steps, and don't
report the change until you have read it back.

- **Branch:** Settings > Pages > Source "Deploy from a branch", then the branch and `/ (root)` or `/docs`. Removing
  that folder later breaks the build.
- **Workflow:** Settings > Pages > Source "GitHub Actions". The deploy job needs `pages: write` and `id-token: write`
  and the `github-pages` environment. Give no other job those permissions, pin each action to a full commit, and let
  only the default branch deploy.
- **Custom domain:** set it in the settings or the API. A `CNAME` file alone doesn't set it.

Sources: [publishing source](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site),
[custom workflows](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages).

## Check each layer separately

One layer passing says nothing about the next. Report them as three findings.

| Layer | How to check | What it shows |
|---|---|---|
| Source | `scripts/audit.py` | Tags and files are in this checkout |
| Local build | Build it with the project's own command, serve the output under the real base path and open every page | The generated pages work |
| Live site | The commands below, signed out | Visitors get that build |

For the local build, use the browser tests the project already has. On every route check the status, one main heading,
the links, images and scripts, and run the accessibility rules and look for sideways scrolling at a phone and a desktop
width. A site under `name.github.io/project/` breaks when a link assumes the root, so test with that prefix.

For the live site:

```sh
gh api 'repos/{owner}/{repo}/pages/builds/latest' --jq '.status, .commit'    # published from a branch
gh run list --workflow <pages workflow> --limit 1 --json headSha,conclusion  # published by a workflow
git ls-remote origin <publishing branch>                                     # the commit it should be
curl -sSL -o /dev/null -w '%{http_code} %{url_effective}\n' <public address>
```

- `status` must be `built` and the commit must be the one you mean to announce. Otherwise the site is `failed`, or
  `unknown` while a build is running. ([Pages API](https://docs.github.com/en/rest/pages/pages))
- `curl` sends no cookies, so it sees what a visitor sees. Fetch every address in the sitemap, and the preview image.
- Compare one line that changed in that commit with the live page. Caches can serve the older page for a while.

## Metadata

| Item | Rule |
|---|---|
| Title and description | One of each per page, describing that page |
| Canonical | `<link rel="canonical">` or an HTTP header, with the full address. A strong hint, not a requirement ([Google](https://developers.google.com/search/docs/crawling-indexing/consolidate-duplicate-urls)) |
| Preview image | `og:image` with a full address that opens signed out |
| Sitemap | Full addresses only. A site of about 500 pages or fewer with good internal links may not need one, and submitting it is only a hint ([overview](https://developers.google.com/search/docs/crawling-indexing/sitemaps/overview), [format](https://developers.google.com/search/docs/crawling-indexing/sitemaps/build-sitemap)) |
| robots.txt | Counts only at the root of the host, so the one in a project site under `/project/` does nothing. It doesn't keep a page out of results: use `noindex` or a password for that ([introduction](https://developers.google.com/search/docs/crawling-indexing/robots/intro), [location](https://developers.google.com/search/docs/crawling-indexing/robots/create-robots-txt)) |

Being indexed is a separate fact. Without the owner's search console, report it as `unknown`.

## Needs its own approval

Turning Pages on or changing its source, a custom domain, the repository's homepage, description and topics, a search
console property, analytics, and any production deployment.
