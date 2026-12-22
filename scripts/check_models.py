#!/usr/bin/env python3
"""Check available models from Gemini and Groq APIs."""

import os
import httpx
from dotenv import load_dotenv

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")


async def check_gemini_models():
    """Fetch available Gemini models."""
    print("=" * 60)
    print("Checking Gemini Models...")
    print("=" * 60)
    
    if not GEMINI_API_KEY:
        print("ERROR: GEMINI_API_KEY not set")
        return
    
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}"
    
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            
            models = data.get("models", [])
            print(f"\nFound {len(models)} models:")
            
            for model in models:
                name = model.get("name", "").replace("models/", "")
                display_name = model.get("displayName", "")
                supported_methods = model.get("supportedGenerationMethods", [])
                print(f"  - {name} ({display_name}) - Methods: {supported_methods}")
                
            # Check if our target model exists
            target = "gemini-2.5-flash"
            found = any(target in m.get("name", "") for m in models)
            print(f"\nTarget model '{target}' found: {found}")
            
    except httpx.HTTPStatusError as e:
        print(f"HTTP Error: {e.response.status_code} - {e.response.text}")
    except Exception as e:
        print(f"Error: {e}")


async def check_groq_models():
    """Fetch available Groq models."""
    print("\n" + "=" * 60)
    print("Checking Groq Models...")
    print("=" * 60)
    
    if not GROQ_API_KEY:
        print("ERROR: GROQ_API_KEY not set")
        return
    
    url = "https://api.groq.com/openai/v1/models"
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}"}
    
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            
            models = data.get("data", [])
            print(f"\nFound {len(models)} models:")
            
            for model in models:
                model_id = model.get("id", "")
                owned_by = model.get("owned_by", "")
                print(f"  - {model_id} (by {owned_by})")
                
            # Check if our target model exists
            target = "openai/gpt-oss-120b"
            found = any(target == m.get("id", "") for m in models)
            print(f"\nTarget model '{target}' found: {found}")
            
    except httpx.HTTPStatusError as e:
        print(f"HTTP Error: {e.response.status_code} - {e.response.text}")
    except Exception as e:
        print(f"Error: {e}")


async def main():
    await check_gemini_models()
    await check_groq_models()


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())