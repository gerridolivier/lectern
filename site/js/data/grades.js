// The gradebook, course by course.
import { epoch, plain } from "../core/text.js";
import { gradeString, listCourses, settle } from "./courses.js";

// Only what Moodle's own fields say. A missing mark is not proof that nothing
// was marked, so no more than this is claimed.
function whyNoMark(item) {
  const notes = [];
  if (item.gradeishidden) notes.push("Hidden by the lecturer.");
  if (item.status === "dropped") notes.push("Dropped from the course total.");
  if (item.gradeneedsupdate) notes.push("Moodle says it needs recalculating.");
  if (!notes.length) {
    if (epoch(item.gradedategraded)) notes.push("Moodle records it as marked, but shows no mark.");
    else if (epoch(item.gradedatesubmitted)) notes.push("Submitted, but not marked yet.");
    else notes.push("No mark recorded.");
  }
  return notes.join(" ");
}

function toItem(item) {
  const isTotal = item.itemtype === "course";
  const grade = item.graderaw === null || item.graderaw === undefined ? null : Number(item.graderaw);
  const gradeText = gradeString(item.gradeformatted);
  return {
    name: isTotal ? "Course total" : plain(item.itemname) || "Unnamed item",
    type: item.itemmodule || item.itemtype || "",
    isTotal,
    grade,
    outOf: item.grademax === null || item.grademax === undefined ? null : Number(item.grademax),
    gradeText,
    percentText: gradeString(item.percentageformatted),
    feedbackHtml: item.feedback || "",
    note: grade === null && !gradeText ? whyNoMark(item) : "",
  };
}

export async function grades(client) {
  const courses = await listCourses(client);
  const results = await settle(courses, (c) =>
    client.call("gradereport_user_get_grade_items", { courseid: c.id, userid: client.userid }));
  const out = { courses: [], problems: [] };
  courses.forEach((course, i) => {
    if (results[i].status === "rejected") {
      out.problems.push(`Couldn't load marks for ${course.name}.`);
      return;
    }
    const items = (results[i].value.usergrades ?? [])
      .flatMap((u) => u.gradeitems ?? [])
      // Unnamed category rows are only structure.
      .filter((g) => g.itemname || !["category", "", null, undefined].includes(g.itemtype))
      .map(toItem);
    out.courses.push({ courseId: course.id, courseName: course.name, items });
  });
  return out;
}
