import { Routes, Route, Navigate } from 'react-router-dom'
import Header    from './shared/components/Header.jsx'
import Nav       from './shared/components/Nav.jsx'
import HomePage  from './shared/components/HomePage.jsx'
import DemoBanner, { DemoUnavailable, useDemoInfo } from './shared/components/DemoBanner.jsx'
import styles    from './App.module.css'

/**
 * Tool registry — one entry per migrated tool.
 *
 * Adding a new tool is one import + one entry here. The Nav generates
 * itself from this list, and the router maps each entry to its route.
 * The list is sorted by label, so entries can be added in any order.
 */
import AccommodationsAuditPage from './tools/accommodations_audit/AuditPage.jsx'
import CanvasTabAuditorPage    from './tools/canvas_tab_auditor/TabAuditPage.jsx'
import RespondusSettingsPage   from './tools/respondus_settings/RespondusPage.jsx'
import UsersWithoutSisIdPage   from './tools/users_without_sis_id/UsersPage.jsx'
import PublishCoursesPage      from './tools/publish_courses/PublishPage.jsx'
import CanvasStringSearchPage  from './tools/canvas_string_search/SearchPage.jsx'
import OlStudentActivityPage   from './tools/ol_student_activity/ActivityPage.jsx'
import TeacherActivityReportPage from './tools/teacher_activity_report/TeacherActivityPage.jsx'
import TiiClarityCoursesPage    from './tools/tii_clarity_courses/TiiClarityPage.jsx'
import MsLtiReportPage          from './tools/ms_lti_report/MsLtiPage.jsx'
import ReadyGoFeedPage          from './tools/readygo_feed/ReadyGoPage.jsx'
import DeleteInactivePage       from './tools/delete_inactive/DeleteInactivePage.jsx'
import PortfolioProvisioningPage from './tools/portfolio_provisioning/PortfolioProvisioningPage.jsx'
import PortfolioCopyPage         from './tools/portfolio_copy/PortfolioCopyPage.jsx'
import DownloadCourseContentPage from './tools/download_course_content/DownloadCourseContentPage.jsx'
import GradebookExportPage       from './tools/gradebook_export/GradebookExportPage.jsx'
import PdfToDocxPage             from './tools/pdf_to_docx/PdfToDocxPage.jsx'
import LpiManagementPage         from './tools/lpi_management/LpiManagementPage.jsx'
import UploadBlanksPage          from './tools/upload_blanks/UploadBlanksPage.jsx'
import GkStudentActivityPage     from './tools/gk_student_activity/GkActivityPage.jsx'

const TOOLS = [
  {
    path:  '/accommodations_audit',
    slug:  'accommodations_audit',
    label: 'Accommodations Audit',
    component: AccommodationsAuditPage,
  },
  {
    path:  '/canvas_tab_auditor',
    slug:  'canvas_tab_auditor',
    label: 'Canvas Tab Auditor',
    component: CanvasTabAuditorPage,
  },
  {
    path:  '/respondus_settings',
    slug:  'respondus_settings',
    label: 'Respondus Settings',
    component: RespondusSettingsPage,
  },
  {
    path:  '/users_without_sis_id',
    slug:  'users_without_sis_id',
    label: 'Users Without SIS ID',
    component: UsersWithoutSisIdPage,
  },
  {
    path:  '/publish_courses',
    slug:  'publish_courses',
    label: 'Publish Courses',
    component: PublishCoursesPage,
  },
  {
    path:  '/canvas_string_search',
    slug:  'canvas_string_search',
    label: 'Canvas String Search',
    component: CanvasStringSearchPage,
  },
  {
    path:  '/ol_student_activity',
    slug:  'ol_student_activity',
    label: 'Online Student Activity',
    component: OlStudentActivityPage,
  },
  {
    path:  '/teacher_activity_report',
    slug:  'teacher_activity_report',
    label: 'Teacher Activity Report',
    component: TeacherActivityReportPage,
  },
  {
    path:  '/tii_clarity_courses',
    slug:  'tii_clarity_courses',
    label: 'TII Clarity Courses',
    component: TiiClarityCoursesPage,
  },
  {
    path:  '/ms_lti_report',
    slug:  'ms_lti_report',
    label: 'MS LTI Report',
    component: MsLtiReportPage,
  },
  {
    path:  '/readygo_feed',
    slug:  'readygo_feed',
    label: 'ReadyGo Feed',
    component: ReadyGoFeedPage,
  },
  {
    path:  '/delete_inactive',
    slug:  'delete_inactive',
    label: 'Delete Inactive Enrollments',
    component: DeleteInactivePage,
  },
  {
    path:  '/portfolio_provisioning',
    slug:  'portfolio_provisioning',
    label: 'Portfolio Provisioning',
    component: PortfolioProvisioningPage,
  },
  {
    path:  '/portfolio_copy',
    slug:  'portfolio_copy',
    label: 'Portfolio Copy',
    component: PortfolioCopyPage,
  },
  {
    path:  '/download_course_content',
    slug:  'download_course_content',
    label: 'Download Course Content',
    component: DownloadCourseContentPage,
  },
  {
    path:  '/gradebook_export',
    slug:  'gradebook_export',
    label: 'Gradebook Export',
    component: GradebookExportPage,
  },
  {
    path:  '/pdf_to_docx',
    slug:  'pdf_to_docx',
    label: 'PDF to DOCX',
    component: PdfToDocxPage,
  },
  {
    path:  '/lpi_management',
    slug:  'lpi_management',
    label: 'LPI Management',
    component: LpiManagementPage,
  },
  {
    path:  '/upload_blanks',
    slug:  'upload_blanks',
    label: 'Upload Blank Submissions',
    component: UploadBlanksPage,
  },
  {
    path:  '/gk_student_activity',
    slug:  'gk_student_activity',
    label: 'GK Student Activity',
    component: GkStudentActivityPage,
  },
].sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }))

/**
 * The dashboard shell: header, sidebar nav and the routed page. Each tool in
 * TOOLS gets a route at its path; unknown URLs redirect home. In demo mode
 * (DEMO_MODE=1 on the backend) a banner says so, and tools that can't run
 * against the fake Canvas say why at the top of their page.
 */
export default function App() {
  const demo = useDemoInfo()
  return (
    <div className={styles.app}>
      <Header />
      <DemoBanner info={demo} />
      <div className={styles.layout}>
        <Nav tools={TOOLS} />
        <main className={styles.main}>
          <Routes>
            <Route path="/" element={<HomePage tools={TOOLS} />} />
            {TOOLS.map(t => (
              <Route
                key={t.slug}
                path={t.path}
                element={
                  <>
                    <DemoUnavailable reason={demo?.unavailable?.[t.slug]} />
                    <t.component />
                  </>
                }
              />
            ))}
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </main>
      </div>
    </div>
  )
}
