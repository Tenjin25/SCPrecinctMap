const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

const root = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
const context = vm.createContext({
  CONFIG: { paths: {
    district_contests_dir: './data/district_contests',
    district_contests_state_house_2022_lines_dir: './data/district_contests/state_house_2022_lines',
    district_contests_state_house_2024_lines_dir: './data/district_contests/state_house_2024_lines',
    district_contests_dirs: { '2024': './data/district_contests' }
  } },
  currentDistrictLinesYear: 2024,
  normalizeDistrictLinesYear: y => Number(y),
  getModeledContestDefinition: () => null,
  loadJSON: async file => JSON.parse(fs.readFileSync(path.join(root, file), 'utf8')),
  signedMarginPctFromVotes: (dem, rep, total) => total ? (rep - dem) / total * 100 : 0
});
for (const name of ['isPre2022DirectDistrictRace', 'getActiveDistrictContestsDir', 'getPreferredDistrictSlicePaths',
  'hasCompetitiveMajorPartyDistrictRow', 'districtComparisonMargin',
  'tryLoadDistrictSliceStrict', 'getPreviousDistrictSlice',
  'winnerFromSignedMarginPct', 'flipInfo']) {
  const start = html.search(new RegExp(`    (?:async )?function ${name}\\(`));
  assert.ok(start >= 0, name);
  const end = html.indexOf('\n    }', start) + '\n    }'.length;
  vm.runInContext(html.slice(start, end), context);
}

const loadHouse = year => context.tryLoadDistrictSliceStrict('state_house', 'state_house', year, 2024);
const previousHouse = year => context.getPreviousDistrictSlice('state_house', 'state_house', year, 2024);

test('2026 on 2024 lines loads the actual election and compares with 2024', async () => {
  const current = await loadHouse(2026);
  const previous = await previousHouse(2026);
  assert.ok(current?.general?.results);
  assert.equal(previous.year, 2024);
  const margin = row => context.districtComparisonMargin(row, 'state_house');
  const flip = context.flipInfo(margin(previous.node.general.results['66']), margin(current.general.results['66']));
  assert.equal(flip.flipped, true);
  assert.equal(flip.from, 'R');
  assert.equal(flip.to, 'D');
  assert.equal(previous.node.general.results['66'].dem_votes, 0);
});

test('2024 compares with the 2022 election without exposing it as a 2024-lines slice', async () => {
  const previous = await previousHouse(2024);
  assert.equal(previous.year, 2022);
  assert.match(previous.node.general.results['66'].rep_candidate, /David L\.? O'Neal$/);
  assert.equal(await loadHouse(2022), null);
  const current = await loadHouse(2024);
  assert.ok(current.general.results['66']);
});

test('uncontested House results establish control, while missing and empty rows do not', () => {
  assert.equal(context.districtComparisonMargin({ dem_votes: 0, rep_votes: 100, total_votes: 100 }, 'state_house'), 100);
  assert.equal(context.districtComparisonMargin({ dem_votes: 100, rep_votes: 0, total_votes: 100 }, 'state_house'), -100);
  assert.equal(context.districtComparisonMargin(null, 'state_house'), null);
  assert.equal(context.districtComparisonMargin({}, 'state_house'), null);
  assert.equal(context.districtComparisonMargin({ other_votes: 100, total_votes: 100 }, 'state_house'), null);
  assert.equal(context.districtComparisonMargin({ rep_votes: 100, total_votes: 100 }, 'president'), null);
});


test('all local 2024 and 2026 House flips use consecutive election winners', async () => {
  for (const [year, expected] of [
    [2024, ['52', '102']],
    [2026, ['12', '64', '66', '89', '92', '98', '102', '116', '122']]
  ]) {
    const current = (await loadHouse(year)).general.results;
    const previous = (await previousHouse(year)).node.general.results;
    const flips = Object.keys(current).filter(id => {
      const before = context.districtComparisonMargin(previous[id], 'state_house');
      const after = context.districtComparisonMargin(current[id], 'state_house');
      return before !== null && after !== null && context.flipInfo(before, after).flipped;
    }).sort((a, b) => Number(a) - Number(b));
    assert.deepEqual(flips, expected);
  }
});
