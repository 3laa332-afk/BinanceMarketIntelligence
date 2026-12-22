#!/usr/bin/env node
import fs from "fs";
import {
  printPublishSuccess,
  publish,
  resolveApiKey,
  uploadImage,
} from "../../runtime/binance-skills-hub-main/skills/binance/square-post/scripts/lib.mjs";

// Publish an official Binance Square short image post (contentType=1 with a
// single uploaded image in imageList). One local PNG is uploaded through the
// official presigned-URL flow. Credentials come only from
// BINANCE_SQUARE_OPENAPI_KEY and are never printed.
const args = process.argv.slice(2);
const textIndex = args.indexOf("--text-file");
const imageIndex = args.indexOf("--image");
if (textIndex === -1 || !args[textIndex + 1]) {
  console.error("Error: --text-file is required");
  process.exit(1);
}
if (imageIndex === -1 || !args[imageIndex + 1]) {
  console.error("Error: --image is required");
  process.exit(1);
}

try {
  const raw = fs.readFileSync(args[textIndex + 1]);
  const text = new TextDecoder("utf-8", { fatal: true }).decode(raw);
  if (text.includes("\uFFFD")) throw new Error("unicode_integrity_failed");
  const imagePath = args[imageIndex + 1];
  if (!imagePath.toLowerCase().endsWith(".png")) {
    throw new Error("image_must_be_png");
  }
  const key = resolveApiKey(args);
  const imageUrl = await uploadImage(key, imagePath);
  if (!imageUrl) throw new Error("image_upload_returned_no_url");
  const result = await publish(key, {
    contentType: 1,
    bodyTextOnly: text,
    imageList: [imageUrl],
  });
  printPublishSuccess(result);
} catch (error) {
  console.error(`Failed: ${error.message}`);
  process.exit(1);
}
