import { h } from "../core/dom.js";
import { listCourses } from "../data/courses.js";
import { chip, empty, page } from "./parts.js";

export const title = "Courses";

export async function render({ client }) {
  const courses = await listCourses(client);
  return page("Courses",
    courses.length === 0
      ? empty("You aren't enrolled in any courses yet.")
      : h("ul", { class: "list cards" }, courses.map((course) => h("li", {},
        h("a", { class: "card course-card", href: `#/course/${course.id}` },
          h("h2", {}, course.name || course.shortname),
          h("p", { class: "meta" },
            course.shortname && course.shortname !== course.name ? h("span", {}, course.shortname) : null,
            course.starred ? chip("★ Starred", "info") : null,
            course.visible === false ? chip("Hidden in Moodle") : null))))));
}
