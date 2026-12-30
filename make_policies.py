"""Creates the six fictional Nimbus Tech Pvt. Ltd. policy PDFs in data/."""
from reportlab.platypus import SimpleDocTemplate, Paragraph
from reportlab.lib.styles import getSampleStyleSheet

POLICIES = {
"leave_policy": ("Leave Policy", [
 ("Scope", "This policy applies to all employees of Nimbus Tech. The leave year runs from 1 January to 31 December."),
 ("Casual and Sick Leave", "Full-time employees get 12 days of casual leave and 10 days of sick leave per leave year. Unused casual and sick leave lapses on 31 December. Sick leave of more than 2 consecutive days needs a medical certificate."),
 ("Earned Leave", "Confirmed full-time employees get 18 days of earned leave per year, credited at 1.5 days per month. Up to 30 days can be carried forward. Earned leave must be applied for at least 7 days in advance."),
 ("Probation", "Employees on probation may take casual and sick leave at 1 day of each per completed month. They do not receive earned leave until confirmation. The probation period is 6 months."),
 ("Maternity and Paternity Leave", "Eligible female employees get 26 weeks of paid maternity leave for up to two surviving children. Male employees get 10 working days of paid paternity leave, to be used within 6 months of the child's birth."),
 ("Interns", "Interns get 1 day of paid leave per completed month and no other paid leave."),
]),
"promotion_policy": ("Promotion Policy", [
 ("Promotion Cycle", "Promotions are decided once a year. Nominations open on 1 February and results are announced on 1 April."),
 ("Eligibility", "An employee needs at least 18 months in the current grade and a performance rating of 4 or higher out of 5 in the last annual review. Employees on probation or on a performance improvement plan are not eligible."),
 ("Senior Grades", "Promotion from grade G5 to G6 and above needs at least 30 months in the current grade and approval from the leadership panel."),
 ("Nomination Process", "The reporting manager submits the nomination. A review committee of the department head and an HR partner assesses it."),
 ("Salary Revision", "A promotion carries a salary increase of 8 to 15 percent of fixed pay, effective 1 April."),
 ("Appeals", "An employee may appeal a promotion decision in writing to the HR Head within 15 days of the announcement."),
]),
"attendance_policy": ("Attendance Policy", [
 ("Working Hours", "The standard work week is Monday to Friday, 9 hours per day including a 1 hour break. Core hours are 11:00 AM to 4:00 PM."),
 ("Attendance Recording", "Employees must record check-in and check-out in the HR portal every working day."),
 ("Late Arrival", "Arriving after 11:00 AM counts as a late mark. Three late marks in a calendar month lead to a deduction of half a day of casual leave."),
 ("Regularisation", "A missed check-in or check-out can be regularised within 3 working days with the manager's approval."),
 ("Unauthorised Absence", "Absence without approval is treated as loss of pay. Absence of more than 5 consecutive working days without contact may lead to disciplinary action."),
]),
"wfh_policy": ("Work From Home Policy", [
 ("Eligibility", "Confirmed full-time employees may work from home. Employees on probation and interns may do so only with written approval from the department head."),
 ("Frequency", "Eligible employees may work from home up to 2 days per week. Unused days do not carry forward."),
 ("Approval", "Requests must be raised in the HR portal at least 1 working day in advance and approved by the reporting manager."),
 ("Availability", "Employees working from home must be online during core hours and join meetings with video when requested."),
 ("Equipment and Security", "Only company laptops with VPN may be used for company data. Public Wi-Fi must not be used without VPN."),
]),
"code_of_conduct": ("Code of Conduct", [
 ("Professional Behaviour", "Employees must treat colleagues, clients and vendors with respect. Discrimination and bullying are not allowed."),
 ("Harassment", "Sexual harassment complaints are handled by the Internal Committee. A complaint can be emailed to ic@nimbustech.example, normally within 3 months of the incident."),
 ("Gifts", "Employees may accept gifts worth up to INR 2,000. Anything above this must be declined or declared to HR. Cash gifts are never allowed."),
 ("Confidentiality", "Company and client information must not be shared outside the company, including on public AI tools, without approval."),
 ("Conflict of Interest", "Any outside employment or business interest must be declared to HR and approved in writing before it starts."),
 ("Disciplinary Action", "Violations may lead to a warning, suspension or termination, after the employee has had a chance to respond."),
]),
"grade_policy": ("Grade Policy", [
 ("Scope and Grade Structure", "This policy defines job grades G1 through G7 for full-time employees of Nimbus Tech. Interns are not assigned a job grade."),
 ("Junior Grades (G1 to G2)", "G1 (Associate) and G2 (Senior Associate) cover entry-level and early-career individual contributors who work under manager guidance. Standard probation is 6 months. Promotion eligibility follows the Promotion Policy (at least 18 months in grade and a rating of 4 or higher out of 5 after confirmation)."),
 ("Mid-Level Grades (G3 to G4)", "G3 (Engineer / Analyst) covers independent contributors handling routine deliverables. G4 (Senior Engineer / Senior Analyst) covers experienced contributors who own larger features and mentor junior colleagues. Promotion eligibility follows the Promotion Policy (at least 18 months in grade and a rating of 4 or higher out of 5 after confirmation)."),
 ("Senior and Leadership Grades (G5 to G7)", "G5 (Lead) leads project delivery and technical or functional reviews. G6 (Manager / Principal) owns team outcomes, planning, and cross-functional decisions. G7 (Director / Head) sets department strategy and represents leadership. Promotion from G5 to G6 and above requires at least 30 months in the current grade and approval from the leadership panel, as stated in the Promotion Policy."),
 ("Grade Transitions and Reviews", "Grade assignments are reviewed during the annual promotion cycle (nominations open 1 February, results announced 1 April). A change in grade carries a salary revision of 8 to 15 percent of fixed pay, effective 1 April, as detailed in the Promotion Policy. Employees may query their own grade with HR."),
]),
}

styles = getSampleStyleSheet()
for filename, (title, sections) in POLICIES.items():
    story = [Paragraph(title, styles["Title"]),
             Paragraph("Nimbus Tech Pvt. Ltd. (fictional). Effective date: 1 January 2027.", styles["Italic"])]
    for number, (heading, body) in enumerate(sections, 1):
        story += [Paragraph(f"{number}. {heading}", styles["Heading2"]), Paragraph(body, styles["BodyText"])]
    SimpleDocTemplate(f"data/{filename}.pdf").build(story)
    print("created", filename)
