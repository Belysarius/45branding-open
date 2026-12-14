'use strict';

let active = null;
let stateToken = '';
let waiting = false;
let polling = null;
let progressRetry = 850;
let lastSnapshot = null;
let viewSequence = 0;

const api = '/api/branding';
const phases = {brief: 0, research: 1, concepts: 2, review: 3, approved: 4};
const running = project => ['research', 'concepts'].includes(project?.phase);
const asset = (project, revision, kind) => '/api/branding/asset?' +
  new URLSearchParams({id: project, revision, kind});

function action(text, callback, style = 'ghost') {
  const button = item('button', text);
  button.type = 'button';
  button.className = 'button ' + style;
  button.addEventListener('click', () => perform(button, callback));
  return button;
}

async function perform(button, callback) {
  if (waiting) return;
  waiting = true;
  button.disabled = true;
  button.setAttribute('aria-busy', 'true');
  feedback('');
  try {
    await callback();
  } catch (error) {
    feedback(error.message, true);
  } finally {
    button.disabled = false;
    button.removeAttribute('aria-busy');
    waiting = false;
  }
}

async function shelf(selected = active) {
  const {projects, font_choices: fonts = [], font_marketplaces: marketplaces = []} = await request(api);
  const choices = get('projects');
  choices.replaceChildren(new Option('New project', ''));
  for (const project of projects) choices.append(new Option(project.name, project.id));
  choices.value = selected || '';
  catalogFonts = fonts;
  refreshFontSelectors();
  get('type-pairings').hidden = !catalogFonts.includes('Syne');
  const links = get('font-marketplaces');
  links.replaceChildren(...marketplaces.map(market => {
    const link = item('a', market.title + (market.affiliate ? ' · Affiliate' : '') + ' ↗');
    const url = new URL(market.url);
    if (url.protocol === 'https:') link.href = url.href;
    link.rel = 'noopener noreferrer' + (market.affiliate ? ' sponsored' : '');
    link.target = '_blank';
    return link;
  }));
  get('font-affiliate-disclosure').hidden = !marketplaces.some(market => market.affiliate);
}

const studioStages = [
  ['research', 'Public research', 'Finding relevant identities, color references, and real-world applications.'],
  ['references', 'Reference study', 'Pulling useful visual cues from the references and your brief.'],
  ['ideation', 'Subject studies', 'Exploring what could represent this brand and why.'],
  ['direction', 'Creative direction', 'Choosing a visual idea and deciding how to construct it.'],
  ['sketch', 'Sketching', 'Drawing the idea on the grid and saving the iteration.'],
  ['critique', 'First reading', 'Checking what the sketch communicates at a glance and deciding what needs to change.'],
  ['comparison', 'Brief and reference check', 'Checking lettering, format, meaning, and distinctness.'],
  ['guidelines', 'Identity guidelines', 'Writing the rules for type, color, and applications.'],
  ['artwork', 'Vector production', 'Preparing editable artwork from the reviewed sketch.'],
];
const studioStageInfo = new Map(studioStages.map(([key, title, note]) => [key, {title, note}]));
const runEvents = {
  start: 'Project started', revision: 'Revision requested', restart: 'Fresh direction requested',
  resume: 'Project resumed',
};
const otherEvents = {
  'saved-research': 'Returned to saved research', review: 'Directions ready to review',
  paused: 'Run paused', approved: 'Direction approved',
};
const studioClock = new Intl.DateTimeFormat('en-AE', {timeZone: 'Asia/Dubai', hour: 'numeric', minute: '2-digit', second: '2-digit'});

function renderIdeation(project) {
  const activity = studioStageInfo.get(project.activity);
  const descriptions = {
    brief: 'Start research to follow the session.',
    review: 'The directions are ready for your review.',
    approved: 'The approved kit is ready.',
    paused: activity ? 'Paused at ' + activity.title.toLowerCase() + '. You can review the saved work.' :
      'This run paused. You can review the saved work.',
  };
  get('ideation-panel').dataset.phase = project.phase;
  get('ideation-status').textContent = running(project)
    ? activity?.note || 'Preparing the next step with the saved brief and references.'
    : descriptions[project.phase] || 'Waiting for the next stage.';
  const events = project.events || [];
  const kickoff = events.findIndex(event => Object.hasOwn(runEvents, event.stage));
  const visited = new Set((kickoff < 0 ? events : events.slice(0, kickoff)).map(event => event.stage));
  const visibleStages = project.example ? studioStages.filter(([key]) =>
    !['references', 'ideation', 'guidelines'].includes(key)) : studioStages;
  get('ideation-stages').replaceChildren(...visibleStages.map(([key, title, detail]) => {
    const row = document.createElement('li');
    const state = running(project) && project.activity === key ? 'active' :
      project.phase === 'paused' && project.activity === key ? 'paused' :
      key === 'research' && visited.has('saved-research') ? 'reused' :
      visited.has(key) ? 'done' : ['review', 'approved'].includes(project.phase) ? 'unrecorded' : 'pending';
    const tag = item('span', {active: 'Working', paused: 'Paused', reused: 'Reused', done: 'Completed',
      pending: 'Upcoming', unrecorded: 'No activity recorded'}[state]);
    tag.className = 'stage-state';
    const copy = document.createElement('div');
    copy.append(item('strong', title), item('p', detail));
    row.append(copy, tag);
    row.dataset.state = state;
    if (state === 'active' || state === 'paused') row.setAttribute('aria-current', 'step');
    return row;
  }));
  const sketchCount = project.sketches?.length || 0;
  const revisions = project.sketches?.filter(sketch => sketch.parent) || [];
  const evidence = [
    ['Research', project.research ? 'Saved' : 'Pending', project.research ? 'research' : null],
    ['Sketches', String(sketchCount), sketchCount ? 'canvas-title' : null],
    ['Revisions', String(revisions.length), revisions.length ? 'sketch-' + revisions[0].id : null],
    ['Directions', String(project.concepts.length), project.concepts.length ? 'concept-title' : null],
  ];
  const evidenceList = get('evidence-links');
  const evidenceToken = JSON.stringify(evidence);
  if (evidenceList.dataset.token !== evidenceToken) {
    evidenceList.dataset.token = evidenceToken;
    evidenceList.replaceChildren(...evidence.map(([label, value, target]) => {
      const row = document.createElement('li');
      const content = document.createElement(target ? 'a' : 'div');
      if (target) content.href = '#' + target;
      if (target === 'research') content.addEventListener('click', () => { get('research').open = true; });
      content.append(item('span', label), item('strong', value));
      row.append(content);
      return row;
    }));
  }
  get('activity-history').hidden = !events.length;
  const history = get('activity-events');
  if (history.dataset.latest !== String(events[0]?.id || '')) {
    history.dataset.latest = String(events[0]?.id || '');
    history.replaceChildren(...events.map(event => {
      const label = runEvents[event.stage] || otherEvents[event.stage] || studioStageInfo.get(event.stage)?.title;
      const row = item('li', label || 'Stage recorded');
      const time = item('time', studioClock.format(new Date(event.recorded)));
      time.dateTime = event.recorded;
      row.append(time);
      return row;
    }));
  }
  const saved = [];
  if (project.topic) saved.push('Research topic · ' + project.topic);
  if (project.brief_options?.preferred_font) saved.push('Typeface · ' + project.brief_options.preferred_font);
  const selectedFonts = {logo: 'Wordmark type', heading: 'Heading type', body: 'Body type'};
  for (const [role, font] of Object.entries(project.font_roles || {})) {
    if (selectedFonts[role]) saved.push(selectedFonts[role] + ' · ' + font);
  }
  if (project.brief_options?.client_idea) saved.push('Your idea · ' + project.brief_options.client_idea);
  if (project.reference_count) saved.push(project.reference_count + ' attached reference ' +
    (project.reference_count === 1 ? 'image' : 'images'));
  const savedBrief = get('saved-brief');
  savedBrief.replaceChildren(...saved.map(value => item('li', value)));
  (project.font_files || []).forEach((name, index) => {
    const row = document.createElement('li');
    const link = item('a', name);
    link.href = asset(project.id, index, 'font');
    link.download = name;
    row.append('Attached font · ', link);
    savedBrief.append(row);
  });
}

function setActivity(message, busy = false) {
  const status = get('status');
  if (status.textContent !== message) status.textContent = message;
  get('activity-indicator').hidden = !busy;
}

function progress(project) {
  const phase = project?.phase || 'brief';
  const index = project?.activity === 'research' && running(project) ? 1 :
    phases[phase] ?? (project.research ? 2 : 1);
  const indicator = get('progress');
  indicator.dataset.running = String(running(project));
  Array.from(indicator.children).forEach((step, number) => {
    step.classList.toggle('done', number < index);
    if (number === index) step.setAttribute('aria-current', 'step');
    else step.removeAttribute('aria-current');
  });
  const messages = {
    brief: project ? 'Brief saved. Start research when ready.' : 'Create a brief to start a project.',
    research: project?.example ? 'Loading the fictional research notes…' : 'Collecting public reference evidence…',
    concepts: project?.example ? `Preparing logo directions. ${project?.concepts.length ?? 0} saved.` :
      `Sketching and reviewing directions. ${project?.sketches?.length ?? 0} sketches saved.`,
    review: `${project?.concepts.length ?? 0} directions ready to review.` + (project?.error ? ' ' + project.error : ''),
    approved: 'Approved brand book and kit ready. Native formats await Illustrator.',
    paused: project?.error,
  };
  const stage = studioStageInfo.get(project?.activity);
  const message = running(project) && stage
    ? stage.title + ' · ' + (project.sketches?.length || 0) + ' sketches saved.'
    : messages[phase] || '';
  setActivity(message, running(project));
}

function researchPanel(research) {
  const panel = get('research');
  if (research && panel.hidden) panel.open = true;
  panel.hidden = !research;
  if (!research) return;
  get('retrieved').textContent = research.model === 'curated-example' ?
    'Fictional example' : 'Retrieved ' + research.retrieved.slice(0, 10);
  const queries = research.queries || [];
  get('queries-title').hidden = queries.length === 0;
  get('queries').replaceChildren(...queries.map(value => item('li', value)));
  const suggestions = research.query_suggestions || [];
  get('suggestions-title').hidden = suggestions.length === 0;
  get('suggestions').replaceChildren(...suggestions.map(value => item('li', value)));
  const notes = get('research-notes');
  notes.replaceChildren();
  let bullets;
  for (const line of research.notes.split(/\r?\n/)) {
    const clean = line.replace(/\*\*/g, '').trim();
    if (!clean) { bullets = null; continue; }
    if (/^[-*•]\s/.test(clean)) {
      if (!bullets) { bullets = document.createElement('ul'); notes.append(bullets); }
      bullets.append(item('li', clean.slice(2)));
    } else {
      bullets = null;
      notes.append(item(clean.startsWith('#') ? 'h4' : 'p', clean.replace(/^#+\s*/, '')));
    }
  }
  const list = get('citations');
  list.replaceChildren();
  for (const [url, title] of Object.entries(research.sources)) {
    const link = item('a', title);
    try { if (new URL(url).protocol !== 'https:') continue; } catch { continue; }
    link.href = url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    const row = document.createElement('li');
    row.append(link);
    list.append(row);
  }
  get('citations-title').hidden = list.childElementCount === 0;
}

function renderDesignIntent(intent) {
  const panel = get('design-intent');
  if (intent && panel.hidden) panel.open = true;
  panel.hidden = !intent;
  get('intent-text').replaceChildren();
  if (!intent) return;
  const details = [
    ['What we’re making', intent.deliverable], ['Purpose', intent.purpose],
    ['Audience', intent.audience], ['Theme', intent.theme],
    ['Reference observations', intent.references_used], ['Working assumption', intent.assumption],
  ];
  for (const [label, value] of details) {
    get('intent-text').append(item('p', label + ' — ' + value));
  }
  const list = document.createElement('ol');
  for (const subject of intent.subjects) {
    const row = document.createElement('li');
    row.append(item('strong', subject.subject), item('p', subject.relationship),
      item('p', 'Construction · ' + subject.construction),
      item('p', 'Reading to test · ' + subject.misreading_risk));
    list.append(row);
  }
  get('intent-text').append(item('h4', 'Subjects explored'), list);
}

function showConcept(project, concept) {
  const {revision, plan, contrast} = concept;
  const panel = document.createElement('article');
  panel.className = 'panel concept';
  const logo = document.createElement('img');
  logo.alt = 'Logo artwork for ' + plan.direction;
  logo.src = asset(project.id, revision, 'svg');
  logo.loading = 'lazy';
  const iconSizes = document.createElement('div');
  iconSizes.className = 'icon-sizes';
  for (const size of [16, 32]) {
    const sample = document.createElement('span');
    const thumbnail = document.createElement('img');
    thumbnail.alt = '';
    thumbnail.width = thumbnail.height = size;
    thumbnail.src = logo.src;
    sample.append(thumbnail, size + ' px');
    iconSizes.append(sample);
  }
  iconSizes.setAttribute('aria-label', 'Small-size previews');
  const palette = document.createElement('ul');
  palette.className = 'swatches';
  for (const color of plan.palette) {
    const chip = document.createElement('canvas');
    chip.width = chip.height = 18;
    chip.setAttribute('aria-hidden', 'true');
    const paint = chip.getContext('2d');
    if (paint) {
      paint.fillStyle = color.hex;
      paint.fillRect(0, 0, 18, 18);
    }
    const label = item('li', color.role + ' ' + color.hex);
    label.prepend(chip);
    palette.append(label);
  }
  const guide = document.createElement('details');
  guide.append(item('summary', 'Read draft guidelines'));
  const details = [
    ['Brand signal', plan.brand_signal], ['Inspiration', plan.inspiration],
    ['Expected first read', plan.expected_reading], ['How it’s built', plan.visual_mechanism], ['Positioning', plan.positioning],
    ['Typography', plan.type_system], ['Voice', plan.voice],
    ['Palette rationale', plan.trend_rationale], ['Logo use', plan.logo_use],
    ['Minimum size', plan.minimum_size], ['Clear space', plan.clear_space],
    ['Normal text contrast', contrast + ':1'],
  ];
  for (const [label, value] of details) {
    if (value) guide.append(item('p', label + ' — ' + value));
  }
  const subject = concept.design_intent?.subjects?.[plan.subject_index - 1];
  if (subject) {
    guide.append(item('h4', subject.subject), item('p', subject.relationship),
      item('p', 'Unwanted reading to check — ' + subject.misreading_risk));
  }
  if (plan.alternatives?.length) {
    guide.append(item('h4', 'Other constructions considered'));
    for (const route of plan.alternatives) {
      guide.append(item('p', route.construction + ' — ' + route.tradeoff));
    }
  }
  if (plan.review_notes?.length) {
    const list = document.createElement('ul');
    for (const note of plan.review_notes) list.append(item('li', note));
    guide.append(list);
  }
  if (concept.skill_package) {
    guide.append(item('p', 'Skills v' + concept.skill_package.version + ' — ' +
      concept.skill_package.skills.join(', ')));
  }
  if (concept.model_stages) {
    const models = document.createElement('details');
    models.append(item('summary', 'Models used for this direction'));
    const stages = {
      research: 'Research', reference_analysis: 'Reference study', design_intent: 'Design intent',
      identity: 'Creative direction',
      sketch: 'Sketching', cold_read: 'Blind reading', sketch_critique: 'Critique',
      brief_comparison: 'Brief comparison', guidelines: 'Guidelines', artwork: 'Final artwork',
    };
    for (const [key, label] of Object.entries(stages)) {
      const settings = concept.model_stages[key];
      if (!settings?.model) continue;
      const effort = settings.effort ? ' · ' + settings.effort : '';
      models.append(item('p', label + ' — ' + settings.model + effort));
    }
    guide.append(models);
  }
  const title = item('h3', plan.direction);
  if (project.approved === revision) {
    const label = item('p', 'Approved');
    label.className = 'small';
    panel.append(label);
  }
  panel.append(logo, iconSizes, title, item('p', plan.rationale), palette, guide);
  if (concept.sketch_id) {
    const compare = document.createElement('details');
    const source = document.createElement('img');
    source.src = asset(project.id, concept.sketch_id, 'sketch');
    source.alt = 'Source sketch for ' + plan.direction;
    source.loading = 'lazy';
    compare.append(item('summary', 'Compare the sketch with the final artwork'), source,
      item('p', 'Check the lettering, silhouette and small details against the vector above before approval.'));
    panel.append(compare);
  }
  if (!running(project) && project.phase !== 'brief') {
    const controls = document.createElement('div');
    controls.className = 'actions';
    if (['review', 'approved'].includes(project.phase) && project.approved !== revision) {
      controls.append(action('Approve this direction', async () => {
        await request(api + '/approve', {id: project.id, revision});
        await loadProject(project.id);
      }, 'dark'));
    }
    if (!project.example) {
      const revise = document.createElement('details');
      const {label, input} = revisionField();
      revise.append(item('summary', 'Request changes'), label, action('Generate revision', async () => {
        if (!input.value.trim()) throw new Error('Describe the change you want.');
        await start(project.id, {revise: revision, feedback: input.value});
      }));
      panel.append(revise);
    }
    panel.append(controls);
  }
  return panel;
}

function revisionField() {
  const label = item('label', 'What should change?');
  const input = document.createElement('textarea');
  input.rows = 2;
  input.maxLength = 1200;
  input.placeholder = ' ';
  const control = document.createElement('span');
  control.className = 'field-control';
  control.append(input);
  label.append(control);
  return {label, input};
}

function showSketch(project, sketch) {
  const card = document.createElement('article');
  card.className = 'panel concept sketch-record';
  card.id = 'sketch-' + sketch.id;
  const board = document.createElement('div');
  board.className = 'draft-grid';
  const image = document.createElement('img');
  image.alt = 'Construction sketch for ' + sketch.direction;
  image.src = asset(project.id, sketch.id, 'sketch');
  image.loading = 'lazy';
  board.append(image);
  const heading = document.createElement('div');
  heading.className = 'sketch-title';
  const checked = sketch.comparison && !Object.values(sketch.comparison).includes(false);
  const state = checked ? 'Brief checked' : sketch.issue || sketch.comparison ? 'Needs revision' :
    sketch.critique ? 'Critique saved' : 'Sketch saved';
  const badge = item('span', state);
  badge.className = 'sketch-badge';
  heading.append(item('h3', sketch.direction), badge);
  card.append(board, heading);
  const lineage = item('p', sketch.parent ? 'Revision' : 'Initial sketch');
  lineage.className = 'sketch-lineage';
  if (sketch.parent && project.sketches.some(other => other.id === sketch.parent)) {
    const earlier = item('a', 'Previous sketch');
    earlier.href = '#sketch-' + sketch.parent;
    lineage.append(' · ', earlier);
  }
  card.append(lineage);
  if (sketch.critique) {
    const notes = sketch.critique;
    card.append(item('p', (project.example ? 'Illustrative score ' : 'Model confidence ') + notes.confidence + '/10'),
      item('p', 'Cold read — ' + notes.first_read));
    const review = document.createElement('details');
    const ratio = 'Recognition ' + notes.recognition + '/10 · Originality ' + notes.originality +
      '/10 · Brand fit ' + notes.brand_fit + '/10';
    review.append(item('summary', 'Read the critique'), item('p', ratio),
      item('p', 'Suggested change — ' + notes.next_change));
    if (sketch.expected_letters != null && sketch.expected_letters !== notes.visible_lettering) {
      review.append(item('p', 'Lettering mismatch. Expected ' + (sketch.expected_letters || 'no lettering') +
        ' and read ' + (notes.visible_lettering || 'no lettering') + '.'));
    }
    if (notes.visible_evidence) {
      review.append(item('p', 'Visible evidence — ' + notes.visible_evidence),
        item('p', 'Could another brand use it? ' + notes.swap_test));
      if (!notes.clear_read) review.append(item('p', 'The first reading was unclear.'));
      if (notes.matches_intended_reading === false) {
        review.append(item('p', 'The first impression conflicts with the intended idea.'));
      }
      if (!notes.specific_to_brand) review.append(item('p', 'The construction needs a stronger brand connection.'));
      if (notes.stands_without_explanation === false) {
        review.append(item('p', 'Needs a simpler first impression — ' + notes.complexity_observation));
      }
      if (notes.geometry_observation) {
        const label = notes.geometry_consistent ? 'Geometry' : 'Geometry needs revision';
        review.append(item('p', label + ' — ' + notes.geometry_observation));
      }
    }
    if (sketch.comparison) {
      const labels = {
        matches_format: 'Mark format', matches_lettering: 'Lettering', matches_brief: 'Client brief',
        has_brand_meaning: 'Brand meaning',
      };
      if (sketch.comparison.distinct_from_reference === false) labels.distinct_from_reference = 'Reference distinctness';
      if (sketch.comparison.matches_feedback === false) labels.matches_feedback = 'Requested changes';
      if (sketch.comparison.distinct_direction === false) labels.distinct_direction = 'New construction';
      const list = document.createElement('ul');
      for (const [key, name] of Object.entries(labels)) {
        list.append(item('li', name + (sketch.comparison[key] ? ' — met' : ' — needs work')));
      }
      review.append(list, item('p', sketch.comparison.reference_observation));
      if (sketch.comparison.construction_observation) {
        review.append(item('p', sketch.comparison.construction_observation));
      }
      if (Object.values(sketch.comparison).includes(false)) {
        review.append(item('p', 'Revision needed — ' + sketch.comparison.next_change));
      }
    }
    card.append(review);
  } else if (sketch.issue) {
    card.append(item('p', sketch.issue));
  } else {
    card.append(item('p', running(project) ? 'Visual review in progress' : 'Visual review unavailable'));
  }
  if (!running(project) && !project.example) {
    const revise = document.createElement('details');
    const {label, input} = revisionField();
    revise.append(item('summary', 'Build on this sketch'), label, action('Revise this sketch', async () => {
      if (!input.value.trim()) throw new Error('Describe the change you want.');
      await start(project.id, {sketch: sketch.id, feedback: input.value});
    }));
    card.append(revise);
  }
  return card;
}

const boardSnapshots = new WeakMap();

function renderBoard(container, records, key, project, create) {
  const old = new Map(Array.from(container.children, element => [element.dataset.record, element]));
  const keep = new Set(records.map(record => record[key]));
  for (const [id, element] of old) {
    if (!keep.has(id)) element.remove();
  }
  records.forEach((record, index) => {
    const id = record[key];
    const previous = old.get(id);
    const snapshot = JSON.stringify([project.id, running(project), project.phase, project.approved, record]);
    let element = previous;
    if (!previous || boardSnapshots.get(previous) !== snapshot) {
      element = create(project, record);
      element.dataset.record = id;
      boardSnapshots.set(element, snapshot);
      if (previous) {
        const details = Array.from(previous.querySelectorAll('details'));
        element.querySelectorAll('details').forEach((part, i) => { part.open = details[i]?.open || false; });
        previous.replaceWith(element);
      } else if (running(project)) {
        element.classList.add('evidence-arrived');
      }
    }
    if (container.children[index] !== element) container.insertBefore(element, container.children[index] || null);
  });
}

function render(project) {
  progress(project);
  get('brief-form').hidden = Boolean(project);
  get('project').hidden = !project;
  if (!project) return;
  get('project-name').textContent = project.name;
  get('project-mode').textContent = project.example ? 'Fictional example' : 'Original project';
  const run = get('run-project');
  run.hidden = !['brief', 'paused'].includes(project.phase);
  run.textContent = project.phase === 'paused' ? 'Resume project' : 'Start research';
  renderIdeation(project);
  if (project.id !== lastSnapshot?.id || JSON.stringify(project.research) !== JSON.stringify(lastSnapshot.research)) {
    researchPanel(project.research);
  }
  if (project.id !== lastSnapshot?.id || JSON.stringify(project.design_intent) !== JSON.stringify(lastSnapshot.design_intent)) {
    renderDesignIntent(project.design_intent);
  }
  const sketches = project.sketches || [];
  get('canvas-area').hidden = sketches.length === 0;
  get('sketch-score-note').textContent = project.example
    ? 'Saved example sketches with illustrative scores.' : 'Compare the saved iterations. Scores are model estimates.';
  renderBoard(get('sketches'), sketches, 'id', project, showSketch);
  get('concept-area').hidden = project.concepts.length === 0;
  renderBoard(get('concepts'), project.concepts, 'revision', project, showConcept);
  get('delivery').hidden = !project.approved;
  if (project.approved) get('download').href = asset(project.id, project.approved, 'bundle');
  get('new-direction').hidden = Boolean(project.example) || !['paused', 'review', 'approved'].includes(project.phase);
}

async function loadProject(id) {
  clearTimeout(polling);
  const previous = active;
  active = id || null;
  if (previous !== active) {
    stateToken = '';
    lastSnapshot = null;
    progressRetry = 850;
  }
  const address = new URL(location.href);
  if (active) address.searchParams.set('project', active);
  else address.searchParams.delete('project');
  history.replaceState(null, '', address);
  const sequence = ++viewSequence;
  if (!active) {
    render(null);
    return;
  }
  if (previous !== active) setActivity('Opening project…', true);
  let project;
  try {
    project = await request(api + '?' + new URLSearchParams({id}));
  } catch (error) {
    if (sequence !== viewSequence) return;
    if (running(lastSnapshot)) {
      setActivity('Reconnecting to live progress…', true);
      progressRetry = Math.min(progressRetry * 2, 6000);
      polling = setTimeout(() => loadProject(id).catch(error => feedback(error.message, true)), progressRetry);
      return;
    }
    setActivity('Project status is unavailable.');
    throw error;
  }
  if (sequence !== viewSequence) return;
  const token = JSON.stringify(project);
  if (token !== stateToken || progressRetry !== 850) {
    render(project);
    stateToken = token;
    lastSnapshot = project;
  }
  progressRetry = 850;
  if (running(project)) {
    polling = setTimeout(() => loadProject(id).catch(error => feedback(error.message, true)), 850);
  }
}

async function start(id, extra = {}) {
  setActivity('Starting project…', true);
  try {
    await request(api + '/start', {id, ...extra});
  } catch (error) {
    if (active === id) setActivity('The project could not start.');
    throw error;
  }
  if (active === id) await loadProject(id);
}

function readFileBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',', 2)[1]);
    reader.onerror = () => reject(new Error('The selected file could not be read.'));
    reader.readAsDataURL(file);
  });
}

const imageTypes = ['image/png', 'image/jpeg', 'image/webp'];
const referenceLimit = 4;
const referenceBytes = 280000;
const references = [];
let uploadQueue = Promise.resolve();

function drawReferences() {
  get('reference-list').replaceChildren(...references.map((reference, index) => {
    const card = document.createElement('li');
    const preview = document.createElement('img');
    preview.src = reference.preview;
    preview.alt = '';
    const remove = item('button', 'Remove');
    remove.type = 'button';
    remove.className = 'quiet';
    remove.setAttribute('aria-label', 'Remove reference ' + reference.name);
    remove.addEventListener('click', () => {
      URL.revokeObjectURL(reference.preview);
      references.splice(index, 1);
      drawReferences();
      get('reference-status').textContent = references.length + ' of 4 images selected.';
      (get('reference-list').querySelectorAll('button')[index] || get('reference')).focus();
    });
    card.append(preview, item('span', reference.name), remove);
    return card;
  }));
}

async function prepareReference(file) {
  if (!imageTypes.includes(file.type) || !file.size || file.size > 20_000_000) {
    throw new Error('Choose a PNG, JPEG, or WebP image under 20 MB.');
  }
  const image = await createImageBitmap(file).catch(() => {
    throw new Error('This image could not be opened.');
  });
  const frame = document.createElement('canvas');
  try {
    for (const maxSide of [1600, 1120, 800, 540]) {
      const scale = Math.min(1, maxSide / Math.max(image.width, image.height));
      frame.width = Math.max(1, Math.round(image.width * scale));
      frame.height = Math.max(1, Math.round(image.height * scale));
      const context = frame.getContext('2d');
      if (!context) break;
      context.drawImage(image, 0, 0, frame.width, frame.height);
      const encoded = await new Promise(resolve => frame.toBlob(resolve, 'image/webp', .86));
      if (encoded?.size <= referenceBytes) return encoded;
    }
  } finally {
    image.close();
  }
  throw new Error('This image could not be reduced to 280 KB.');
}

function addReferences(files) {
  const incoming = Array.from(files);
  if (!incoming.length || waiting) return;
  uploadQueue = uploadQueue.then(async () => {
    const notes = [];
    get('reference-status').textContent = 'Preparing images…';
    for (const file of incoming) {
      if (references.length >= referenceLimit) {
        notes.push('The brief can hold up to 4 images.');
        break;
      }
      try {
        const image = await prepareReference(file);
        const bytes = await readFileBase64(image);
        if (references.some(reference => reference.bytes === bytes)) continue;
        references.push({name: file.name || 'Pasted image', preview: URL.createObjectURL(image), bytes});
      } catch (error) {
        notes.push(error.message);
      }
    }
    drawReferences();
    get('reference-status').textContent = [references.length + ' of 4 images selected.', ...notes].join(' ');
  });
}

const picker = get('reference');
picker.addEventListener('change', () => {
  addReferences(picker.files);
  picker.value = '';
});
const dropzone = get('dropzone');
dropzone.addEventListener('dragover', event => {
  if (!event.dataTransfer.types.includes('Files')) return;
  event.preventDefault();
  dropzone.classList.add('dragging');
});
dropzone.addEventListener('dragleave', event => {
  if (!dropzone.contains(event.relatedTarget)) dropzone.classList.remove('dragging');
});
dropzone.addEventListener('drop', event => {
  event.preventDefault();
  dropzone.classList.remove('dragging');
  addReferences(event.dataTransfer.files);
});
document.addEventListener('paste', event => {
  if (get('brief-form').hidden || get('case-dialog').open) return;
  const images = Array.from(event.clipboardData?.files || []).filter(file => imageTypes.includes(file.type));
  if (!images.length) return;
  event.preventDefault();
  addReferences(images);
});

const fontSelectors = [...document.querySelectorAll('[data-font-role]')];
const fontSamples = {logo: get('font-preview'), heading: get('heading-preview'), body: get('body-preview')};
const attachedFonts = [];
let catalogFonts = [];
let fontUpload = Promise.resolve();
let fontId = 0;

function refreshFontSelectors() {
  const named = catalogFonts.map(name => [name, name]);
  const uploaded = attachedFonts.map(font => [font.name + ' (uploaded)', font.id]);
  const choices = [...named, ...uploaded];
  for (const select of fontSelectors) {
    const value = select.value;
    select.replaceChildren(new Option('Let the studio explore', ''), ...choices.map(([label, key]) => new Option(label, key)));
    select.value = choices.some(([, key]) => key === value) ? value : '';
  }
  updateFontPreview();
}

function updateFontPreview() {
  const {logo} = fontSamples;
  logo.textContent = get('brand').value.trim() || 'Your brand name';
  for (const select of fontSelectors) {
    const sample = fontSamples[select.dataset.fontRole];
    const uploaded = attachedFonts.find(font => font.id === select.value);
    sample.hidden = !select.value;
    sample.dataset.font = uploaded ? '' : select.value;
    sample.style.fontFamily = uploaded ? uploaded.face.family + ', sans-serif' : '';
  }
  get('type-specimen').hidden = fontSelectors.every(select => !select.value);
}

function showFontAttachments() {
  const permission = get('font-permission');
  permission.required = attachedFonts.length > 0;
  get('font-permission-label').hidden = !permission.required;
  if (!permission.required) permission.checked = false;
  get('font-files-list').replaceChildren(...attachedFonts.map(font => {
    const row = item('li', font.name);
    const remove = item('button', 'Remove');
    remove.type = 'button';
    remove.className = 'quiet';
    remove.setAttribute('aria-label', 'Remove font ' + font.name);
    remove.addEventListener('click', () => {
      document.fonts.delete(font.face);
      attachedFonts.splice(attachedFonts.indexOf(font), 1);
      showFontAttachments();
      refreshFontSelectors();
      get('font-upload-status').textContent = attachedFonts.length + ' of 3 font files attached.';
      get('font-files').focus();
    });
    row.append(remove);
    return row;
  }));
}

async function addFonts(files) {
  const errors = [];
  for (const file of files) {
    if (attachedFonts.length === 3) { errors.push('You can attach up to three fonts.'); break; }
    try {
      if (!/\.(ttf|otf)$/i.test(file.name) || !file.size || file.size > 512 * 1024 || file.name.length > 120) {
        throw new Error('Choose a TTF or OTF file up to 512 KB.');
      }
      const buffer = await file.arrayBuffer();
      const data = await readFileBase64(file);
      if (attachedFonts.some(font => font.data === data)) throw new Error('This font is already attached.');
      const id = 'upload-' + ++fontId;
      const face = new FontFace('BrandingFont' + fontId, buffer);
      await face.load();
      document.fonts.add(face);
      attachedFonts.push({id, name: file.name, data, face});
      refreshFontSelectors();
      const available = fontSelectors.find(select => !select.value);
      if (available) available.value = id;
    } catch (error) {
      errors.push(error instanceof DOMException ? 'This font file could not be previewed.' : error.message);
    }
  }
  showFontAttachments();
  updateFontPreview();
  get('font-upload-status').textContent = [...new Set(errors)].concat(attachedFonts.length + ' of 3 font files attached.').join(' ');
}

get('font-files').addEventListener('change', event => {
  const files = Array.from(event.currentTarget.files);
  event.currentTarget.value = '';
  fontUpload = fontUpload.then(() => addFonts(files));
});
for (const select of fontSelectors) select.addEventListener('change', updateFontPreview);
for (const pairing of document.querySelectorAll('[data-font-pair]')) {
  pairing.addEventListener('click', () => {
    const choices = pairing.dataset.fontPair.split('|');
    fontSelectors.forEach((select, index) => { select.value = choices[index]; });
    updateFontPreview();
  });
}
get('brand').addEventListener('input', updateFontPreview);

get('projects').addEventListener('change', () => {
  feedback('');
  loadProject(get('projects').value).catch(error => feedback(error.message, true));
});
get('run-project').addEventListener('click', event => perform(event.currentTarget, () => start(active)));
get('start-new-direction').addEventListener('click', event => perform(event.currentTarget, async () => {
  const field = get('new-direction-feedback');
  await start(active, {restart: true, feedback: field.value.trim()});
  field.value = '';
  get('new-direction').open = false;
}));
function updateLetteringField() {
  const required = get('mark-type').value === 'monogram';
  get('letters-field').hidden = !required;
  get('letters').required = required;
}
get('mark-type').addEventListener('change', updateLetteringField);
updateLetteringField();
get('brief-form').addEventListener('submit', event => {
  event.preventDefault();
  perform(get('create'), async () => {
    await Promise.all([uploadQueue, fontUpload]);
    if (!get('font-permission').reportValidity()) return;
    const roles = {};
    for (const select of fontSelectors) {
      if (!select.value) continue;
      const upload = attachedFonts.findIndex(font => font.id === select.value);
      roles[select.dataset.fontRole] = upload === -1 ? select.value : {upload};
    }
    const project = await request(api + '/create', {
      name: get('brand').value, topic: get('topic').value, brief: get('brief').value,
      mark_type: get('mark-type').value || undefined, lettering: get('letters').value,
      font_roles: roles, font_files: attachedFonts.map(({name, data}) => ({name, data})),
      font_permission: get('font-permission').checked, client_idea: get('client-idea').value,
      references: references.map(reference => reference.bytes),
    });
    await shelf(project.id);
    await loadProject(project.id);
    get('brief-form').reset();
    updateLetteringField();
    for (const font of attachedFonts.splice(0)) document.fonts.delete(font.face);
    showFontAttachments();
    refreshFontSelectors();
    get('font-upload-status').textContent = '';
    for (const reference of references.splice(0)) URL.revokeObjectURL(reference.preview);
    drawReferences();
    get('reference-status').textContent = '';
  });
});
async function initialize() {
  const session = await request('/api/state');
  setSession(session, 'feedback');
  const connection = get('connection');
  connection.textContent = session.provider ? `Studio ready. Image generation: ${session.image_backend}.` : 'Set up the reasoning and image backends on the server before starting projects.';
  const selected = new URLSearchParams(location.search).get('project');
  await shelf(selected);
  await loadProject(get('projects').value);
}
setActivity('Loading studio…', true);
initialize().catch(error => {
  setActivity('The studio could not load.');
  feedback(error.message, true);
});
