# Skill: job research (success profile)

Adapted from varunr89/resume-tailoring-skill (MIT, research-prompts.md) for a one-shot pipeline: no user checkpoints, no LinkedIn profile scraping.

## Web policy
- Search only about this company and this role. At most 3 searches and 3 page fetches in total.
- Skip the web entirely when the posting already says what the company does and who it serves.
- Never research the candidate, salary sites, or unrelated listings.

## Read the posting for
1. Explicit requirements, split into must-have (required, "you have", years of experience) and nice-to-have (preferred, bonus, "ideally").
2. Exact keyword phrases: job title and its variants, skills, tools, platforms, channels, methods, metrics, industry terms. Keep the posting's spelling and wording ("performance creative", not "creative performance").
3. Repetition and position: terms that appear in the title, the first paragraph, or more than once matter most.
4. Implicit preferences: stage (startup, scale-up, enterprise), pace, ownership level, remote culture, values language they repeat.
5. Role archetype: hands-on individual contributor, people leader, cross-functional operator, or a mix. Note the seniority signals.
6. Red flags: overqualification, a domain the candidate lacks, hard requirements (licences, clearances, location) the resume cannot meet.

## Company context (only if needed)
Mission and product, business model and customers, stage and size, and any recent launch or news that explains why the role exists.

## Output: success profile
- Core requirements: each with the posting phrase as evidence.
- Valued capabilities: nice-to-haves and why they matter here.
- Cultural signals: the words they use about how they work.
- Terminology map: the candidate's own terms → the posting's terms for the same thing (e.g. "ad creative" → "performance creative").
- Risks: gaps or mismatches, and how the resume should handle them truthfully (or leave them for the cover letter).
