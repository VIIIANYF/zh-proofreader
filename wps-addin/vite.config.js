import { fileURLToPath, URL } from "node:url";

import { defineConfig } from "vite";
import { copyFile } from "wpsjs/vite_plugins";

export default defineConfig({
    base: "./",
    plugins: [
        copyFile({ src: "manifest.xml", dest: "manifest.xml" }),
        copyFile({ src: "js", dest: "js" }),
        copyFile({ src: "images", dest: "images" }),
        copyFile({ src: "ui", dest: "ui" }),
        copyFile({ src: "main.js", dest: "main.js" }),
        copyFile({ src: "ribbon.xml", dest: "ribbon.xml" })
    ],
    resolve: {
        alias: {
            "@": fileURLToPath(new URL("./src", import.meta.url))
        }
    },
    server: {
        host: "127.0.0.1"
    }
});
