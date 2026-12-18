/**
 * Tool catalog: the plain-language description of each tool (home page
 * tile, Tool Guide) and whether it changes Canvas.
 *
 * Which role a tool is listed under is NOT here: it comes from the roles on
 * the Permissions page (GET /api/me returns them; see api/permissions.py),
 * so moving a tool to another role is done there, with no code change. Each
 * tool belongs to one role at most. groupTools() builds the sidebar, home
 * page and Tool Guide groups from those roles.
 *
 * Rules (checked in App.test.jsx):
 * - every tool in App.jsx's TOOLS has an entry here, and vice versa;
 * - the tools that change Canvas (changesCanvas: true) are listed together in
 *   the Changes Canvas group, last, whatever their role.
 */

export const CHANGES_CANVAS = 'changes_canvas'

/** The group the Canvas-changing tools are listed in, last and set apart as a warning. */
export const CHANGES_CANVAS_SECTION = {
  id: CHANGES_CANVAS,
  title: 'Changes Canvas',
  description:
    'These tools create, change or delete things in Canvas. Every one starts with a preview or dry run: ' +
    'check its result before a real run.',
  warning: true,
}

/**
 * Per tool: the Tool Guide text.
 *   tagline   - a few words for the home page tile
 *   summary   - what it does (one or two sentences)
 *   when      - when staff run it
 *   needs     - what you need before running it
 *   changes   - (Canvas-changing tools) exactly what a real run changes
 *   undo      - (Canvas-changing tools) how to reverse it, if at all
 *   note      - (optional) something important to know, shown as "Good to know"
 */
export const TOOL_INFO = {
  ol_student_activity: {
    tagline: 'Online students falling behind or gone quiet',
    summary:
      'Per-student report for every online section in a term: current score and a failing flag, missing and ' +
      'late assignments, page views, participations, and the last time each student viewed or participated.',
    when: 'During a term, to find online students who are falling behind or have gone quiet.',
    needs: 'A term. Choose undergraduate, graduate or both.',
  },
  teacher_activity_report: {
    tagline: 'How online instructors engage with their students',
    summary:
      'For every online course and teacher in a term: each student’s score, last interaction with the ' +
      'teacher, ungraded assignments, and how many submission comments the teacher has left them.',
    when: 'During a term, to see which online instructors are engaging with their students.',
    needs: 'A term. It signs in to Canvas automatically with the admin account, which takes a moment to start.',
  },
  gk_student_activity: {
    tagline: 'GK students who haven’t opened their course',
    summary:
      'Lists students in the GK Chesterton dual-enrollment courses who have never opened their ' +
      'course in Canvas, with their parents’ emails when the Slate export is uploaded.',
    when: 'During the school year, to find GK students who haven’t started.',
    needs: 'A Spring term. Upload the latest Slate parent-email export on the page to fill in parent emails.',
  },
  readygo_feed: {
    tagline: 'ReadyGo upload files for the term’s online courses',
    summary:
      'Builds the ReadyGo upload files for a term’s online courses, split by graduate/undergraduate and ' +
      'by session (first 8 weeks, second 8 weeks, full semester).',
    when: 'Weekly, or whenever someone requests it.',
    needs: 'A term. Check the CSVs before uploading them to ReadyGo.',
  },
  accommodations_audit: {
    tagline: 'Quiz accommodations checked against the Center for Student Success report',
    summary:
      'Two reports. Compare to Center for Student Success report: checks Canvas quizzes against the accommodations the ' +
      'Center for Student Success approved (extra time, split tests, spell check) and flags anything missing or ' +
      'unapproved. Extensions & attempts: lists every student with a later quiz date or extra attempts.',
    when:
      'The comparison: at the start of a term, and again whenever accommodation letters change. ' +
      'Extensions & attempts: as needed.',
    needs:
      'For the comparison, the current Center for Student Success approved-accommodations report (uploaded once on the ' +
      'page). Then a term, course, quiz ' +
      'or student. Try one course before a whole term.',
  },
  catechism_assessment: {
    tagline: 'The CCC Assessment exams, blueprint by blueprint',
    summary:
      'The twice-a-semester Catechism (CCC) Assessment exams for a term, in two parts. Review checks each ' +
      'THE-101/110/115 blueprint’s exam dates, locks, sync and associations against the dates you enter, then ' +
      'each section’s clean-up after the sync, and changes nothing. Update does it in Canvas: sets the ' +
      'blueprints’ dates, associates this term’s sections, syncs, and cleans up each section (duplicate exams ' +
      'and pages, empty groups and modules, the module right after Week 2). GK sections are skipped.',
    when: 'Before the semester: Update once the term’s sections exist, then Review to confirm.',
    needs: 'The term, and when Exam 1 and Exam 2 open and close, for Main campus & online and for Gaming, Austria.',
    note: 'Update shows every change before you apply it; you can leave a course out or change any section’s blueprint. ' +
      'Choose Beta or Test on the form to try it out first.',
  },
  respondus_settings: {
    tagline: 'LockDown Browser setup, course by course',
    summary:
      'Respondus LockDown Browser setup, in two parts. Audit checks each course: the tab is turned on, practice ' +
      '("Test out") quizzes exist, and the standard student help items are published, and changes nothing. ' +
      'Update fixes it in Canvas for courses with Respondus exams: turns the tab on, sets up the "Respondus ' +
      'Lockdown Browser" module with the download and video links, the Quick Start Guide and practice quiz ' +
      'for each quiz engine (copied from E-Learning File Sharing), publishes them, and deletes the other ' +
      'engine’s guide and practice quiz.',
    when: 'At the start of a term, or before exams: Update, then Audit to confirm.',
    needs: 'One or more terms.',
    note: 'Update shows every change before you apply it, and you can leave courses out. Respondus has no API: ' +
      'whether a copied practice quiz requires LockDown Browser is checked by hand in its LockDown Browser tab. ' +
      'Choose Beta or Test on the form to try it out first.',
  },
  pdf_to_docx: {
    tagline: 'Turn a PDF into an editable Word file',
    summary: 'Turns one PDF into an editable Word file. It doesn’t use Canvas at all.',
    when: 'Whenever an instructor’s syllabus, handout or form arrives only as a PDF and needs editing or remediation.',
    needs: 'The PDF. It’s converted on the server, sent back as a download, and deleted right away.',
  },
  lpi_management: {
    tagline: 'The IASystems course-evaluation request list',
    summary:
      'Builds the IASystems course-evaluation Request List for a term: assigns each section an evaluation form, ' +
      'works out the open, close and reports-available dates, and looks up each instructor’s name. ' +
      'Co-taught sections are listed separately for manual review.',
    when: 'Once the term’s Section Master export is ready.',
    needs:
      'The Section Master export and the Online Natural Science Core list (stored on the page), plus past ' +
      'terms’ evaluation lists if you have them. Check the output before uploading it to IASystems.',
  },
  canvas_tab_auditor: {
    tagline: 'Which courses show a given tool or tab',
    summary: 'Finds which courses in the chosen terms have a given tool or tab (LockDown Browser, Zoom, …) in their course navigation.',
    when: 'Before rolling out or retiring a tool, or whenever you need to know where it is used.',
    needs: 'The exact tab name (case-sensitive) and one or more terms.',
  },
  canvas_string_search: {
    tagline: 'Find text or outdated links across courses',
    summary:
      'Finds every place a piece of text appears in one or more courses: assignments, discussions, pages, ' +
      'quizzes, module links and announcements. A library mode searches for all the old library link addresses at once.',
    when: 'Before a term starts, or after a vendor or web address changes, to find outdated links or wording.',
    needs: 'The courses’ SIS IDs, and the text to find (or library mode).',
  },
  ms_lti_report: {
    tagline: 'Courses still using OneNote or Office 365',
    summary: 'Finds courses in a term that still use the Microsoft OneNote (Class Notebook) or Office 365 integrations, and where.',
    when: 'Before changing or retiring the Microsoft integration, or to contact affected instructors.',
    needs: 'A term.',
  },
  tii_clarity_courses: {
    tagline: 'Turnitin Clarity assignments and their feed file',
    summary: 'Finds every assignment that uses Turnitin Clarity and exports the feed file Turnitin’s Clarity setup expects.',
    when: 'Once per term, after courses have been built.',
    needs: 'Terms to search (the usual list is filled in).',
  },
  users_without_sis_id: {
    tagline: 'Canvas accounts with no SIS ID',
    summary:
      'Lists every Canvas user with no SIS ID: manually created accounts, guest and test users, and gaps in the ' +
      'SIS feed that need cleaning up.',
    when: 'Any time you want a current list. It’s safe to run whenever.',
    needs: 'Nothing. Optionally double-check each user’s logins (slower, more accurate).',
  },
  download_course_content: {
    tagline: 'Back up a term’s courses in one ZIP',
    summary: 'Backs up every course in a term as a Canvas export file, packed into one encrypted ZIP.',
    when: 'At the end of a term, or before course shells are deleted or reset.',
    needs: 'A term. It’s slow and the download is large, so try a small term first.',
  },
  gradebook_export: {
    tagline: 'Every gradebook in a term, in one ZIP',
    summary: 'Downloads the gradebook of every published course in a term into one password-protected ZIP.',
    when: 'At the end of a term, or when a records request needs a full snapshot of grades.',
    needs: 'A term and a password for the ZIP. It signs in to Canvas automatically with the admin account.',
  },
  publish_courses: {
    tagline: 'Publish or unpublish a term’s courses',
    changesCanvas: true,
    summary:
      'Publishes (or unpublishes) every course in a term at once, optionally only online or only on-ground ' +
      'sections. Courses with nobody enrolled are left alone.',
    when: 'At the start of a term to publish, or to pull a term’s courses back.',
    needs: 'A term. Dry run is on by default: check the preview list first.',
    changes: 'The published state of every listed course.',
    undo:
      'Run it again with the opposite action on the same term, except that a published course with ' +
      'student submissions can’t be unpublished.',
    note: 'Published courses that already have student submissions cannot be unpublished. Canvas refuses, ' +
      'and the run lists them as failed.',
  },
  delete_inactive: {
    tagline: 'Remove dropped enrollments after add/drop',
    changesCanvas: true,
    summary:
      'Deletes inactive enrollments (dropped students and removed staff) from every course in a sub-session, ' +
      'so they no longer show in course rosters.',
    when: 'Once each sub-session’s add/drop period is over.',
    needs: 'The sub-session. Always do a dry run first and download its rollback file.',
    changes: 'Permanently deletes the listed enrollments.',
    undo: 'Canvas has no undo. Re-import the run’s rollback CSV through Canvas SIS Import.',
  },
  portfolio_provisioning: {
    tagline: 'Create a new hire’s portfolio course',
    changesCanvas: true,
    summary:
      'Creates the faculty portfolio course for a new hire in their department’s sub-account and enrolls ' +
      'them as its teacher. One hire from the form, or many from an Excel sheet.',
    when: 'When new faculty join.',
    needs: 'The professor (name, email, username or SIS ID) and their department. Try one hire first.',
    changes: 'Creates a course and a teacher enrollment for each hire. Nothing is changed or deleted.',
    undo: 'Delete the course by hand in Canvas.',
  },
  portfolio_copy: {
    tagline: 'Make review copies of faculty portfolios',
    changesCanvas: true,
    summary:
      'Makes review copies of existing faculty portfolios: all of them into the Faculty Awards review ' +
      'sub-account, or chosen faculty into Tenure & Promotion.',
    when: 'Once per review cycle.',
    needs: 'The profile (Faculty Awards or Tenure & Promotion) and, for Tenure & Promotion, the faculty. Check the environment (Live / Beta) on the form.',
    changes: 'Creates a new course for each portfolio and copies its content in. The original portfolios are untouched.',
    undo: 'Delete unwanted copies by hand in Canvas. Running the same profile twice makes duplicates.',
  },
}

const byLabel = (a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base' })

/**
 * Which role each tool is listed under: slug -> role, from the roles' tool
 * lists (the first role listing a tool wins, should one ever be in two).
 */
export function toolOwners(roles = []) {
  const owners = {}
  for (const role of roles) {
    for (const slug of role.tools || []) {
      if (!owners[slug]) owners[slug] = role
    }
  }
  return owners
}

/** The name of the role a tool belongs to, or null. */
export function roleOfTool(slug, roles = []) {
  return toolOwners(roles)[slug]?.name || null
}

/**
 * The tools in TOOLS grouped for the sidebar, home page and Tool Guide:
 * one group per role (in the order given), then "Other tools" (tools in no
 * role), then the Canvas-changing tools together, whatever their role.
 * Each group's tools are sorted by label; empty groups are left out.
 * With no roles at all, the plain tools form one group called "Tools".
 */
export function groupTools(tools, roles = []) {
  const owners = toolOwners(roles)
  const plain = tools.filter(t => !TOOL_INFO[t.slug]?.changesCanvas)
  const roleGroups = roles.map(role => ({
    id: `role-${role.id}`,
    title: role.name,
    tools: plain.filter(t => owners[t.slug] === role).sort(byLabel),
  }))
  const anyRoleGroup = roleGroups.some(g => g.tools.length > 0)
  const other = {
    id: 'other',
    title: anyRoleGroup ? 'Other tools' : 'Tools',
    tools: plain.filter(t => !owners[t.slug]).sort(byLabel),
  }
  const changes = {
    ...CHANGES_CANVAS_SECTION,
    tools: tools.filter(t => TOOL_INFO[t.slug]?.changesCanvas).sort(byLabel),
  }
  return [...roleGroups, other, changes].filter(g => g.tools.length > 0)
}

/** "Instructional Designer" -> "ID"; "Liz and Bri" -> "LB". */
export function initials(title) {
  return title
    .split(/\s+/)
    .filter(w => w && w.toLowerCase() !== 'and')
    .map(w => w[0].toUpperCase())
    .join('')
    .slice(0, 2)
}
