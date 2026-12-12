// Run from the pinned github-profile-trophy checkout. Only its renderer is imported.
import { Card } from "./src/card.ts";
import { COLORS } from "./src/theme.ts";
import { TrophyList } from "./src/trophy_list.ts";
import { UserInfo } from "./src/user_info.ts";
import { RANK } from "./src/utils.ts";

const [username, output] = Deno.args;
const token = Deno.env.get("GITHUB_TOKEN");
if (!/^[A-Za-z0-9-]{1,39}$/.test(username ?? "") || !output || !token) {
  throw new Error("A GitHub username, output path and GitHub Actions token are required");
}

const query = `
  query PublicTrophies($user: String!, $prs: String!, $issues: String!, $after: String) {
    user(login: $user) {
      login
      createdAt
      followers { totalCount }
      contributionsCollection {
        commitContributionsByRepository(maxRepositories: 100) {
          repository { isPrivate }
          contributions(first: 1) { totalCount }
        }
      }
      repositories(first: 50, after: $after, privacy: PUBLIC, ownerAffiliations: OWNER) {
        totalCount
        pageInfo { hasNextPage endCursor }
        nodes {
          createdAt
          stargazerCount
          languages(first: 2, orderBy: {field: SIZE, direction: DESC}) { nodes { name } }
        }
      }
    }
    prs: search(query: $prs, type: ISSUE, first: 1) { issueCount }
    issues: search(query: $issues, type: ISSUE, first: 1) { issueCount }
  }
`;

type Count = { totalCount: number };
type Repo = { createdAt: string; stargazerCount: number; languages: { nodes: { name: string }[] } };
type Repos = Count & { nodes: Repo[]; pageInfo: { hasNextPage: boolean; endCursor: string | null } };
type PublicData = {
  user: {
    login: string;
    createdAt: string;
    followers: Count;
    contributionsCollection: {
      commitContributionsByRepository: { repository: { isPrivate: boolean }; contributions: Count }[];
    };
    repositories: Repos;
  };
  prs: { issueCount: number };
  issues: { issueCount: number };
};

function count(value: number): number {
  if (!Number.isSafeInteger(value) || value < 0) throw new Error("Invalid GitHub activity count");
  return value;
}

async function fetchPage(after: string | null): Promise<PublicData> {
  for (let attempt = 0; attempt < 3; attempt++) {
    let response: Response;
    try {
      response = await fetch("https://api.github.com/graphql", {
        method: "POST",
        redirect: "error",
        signal: AbortSignal.timeout(15_000),
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({ query, variables: {
          user: username, after,
          prs: `is:public is:pr author:${username}`,
          issues: `is:public is:issue author:${username}`,
        } }),
      });
    } catch {
      if (attempt === 2) throw new Error("GitHub GraphQL request failed");
      await new Promise((resolve) => setTimeout(resolve, 1000 * 2 ** attempt));
      continue;
    }
    if (response.ok) {
      const payload = await response.json() as { data?: PublicData; errors?: unknown[] };
      if (payload.errors?.length || payload.data?.user?.login?.toLowerCase() !== username.toLowerCase()) {
        throw new Error("GitHub GraphQL returned an error, rate limit, or incomplete profile data");
      }
      return payload.data;
    }
    const delay = Number(response.headers.get("retry-after") ?? 0);
    if (attempt === 2 || ![429, 500, 502, 503, 504].includes(response.status) || delay > 20) {
      throw new Error(`GitHub GraphQL returned HTTP ${response.status}`);
    }
    await response.body?.cancel();
    await new Promise((resolve) => setTimeout(resolve, 1000 * Math.max(delay || 0, 2 ** attempt)));
  }
  throw new Error("GitHub GraphQL retries exhausted");
}

const first = await fetchPage(null);
const user = first.user;
const repos: Repo[] = [];
const seen = new Set<string>();
let page = user.repositories;
while (true) {
  repos.push(...page.nodes);
  if (!page.pageInfo.hasNextPage) break;
  const cursor = page.pageInfo.endCursor;
  if (!cursor || seen.has(cursor) || seen.size >= 20) throw new Error("Incomplete repository pagination");
  seen.add(cursor);
  page = (await fetchPage(cursor)).user.repositories;
}
if (repos.length !== count(user.repositories.totalCount)) throw new Error("Missing public repositories");
for (const repo of repos) count(repo.stargazerCount);
const commits = user.contributionsCollection.commitContributionsByRepository.reduce((sum, entry) => {
  if (typeof entry.repository.isPrivate !== "boolean") throw new Error("Missing contribution visibility");
  return sum + (entry.repository.isPrivate ? 0 : count(entry.contributions.totalCount));
}, 0);

// The card selects six public measures. The adapter supplies no private counts.
const info = UserInfo.fromCombined({
  createdAt: user.createdAt,
  followers: { totalCount: count(user.followers.totalCount) },
  organizations: { totalCount: 0 },
  contributionsCollection: {
    totalCommitContributions: count(commits),
    restrictedContributionsCount: 0,
    totalPullRequestReviewContributions: 0,
  },
  openIssues: { totalCount: count(first.issues.issueCount) },
  closedIssues: { totalCount: 0 },
  pullRequests: { totalCount: count(first.prs.issueCount) },
  repositories: { totalCount: repos.length, nodes: repos },
});
const titles = ["Stars", "Commits", "PullRequest", "Issues", "Followers", "Repositories"];
const earned = new TrophyList(info).getArray.filter((trophy) => trophy.rank !== RANK.UNKNOWN);
for (const title of ["Experience", "MultiLanguage"]) {
  if (earned.some((trophy) => trophy.filterTitles.includes(title))) titles.push(title);
}
const card = new Card(titles, [], -1, 1, 108, 5, 0, false, false);
const svg = card.render(info, COLORS.radical).trim().replace(/[\t ]+$/gm, "");
await Deno.writeTextFile(output, svg + "\n");
