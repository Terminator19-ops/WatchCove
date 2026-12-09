import { useState, useEffect, useRef } from "react";
import { useParams, useNavigate, Link } from "react-router-dom";

function PlayerPage() {
  const { videoId } = useParams();
  const navigate = useNavigate();
  const [videoUrl, setVideoUrl] = useState(null);
  const [error, setError] = useState(null);
  const videoRef = useRef(null);

  useEffect(() => {
    if (videoId) {
      // Direct video URL - the backend serves the file directly
      setVideoUrl(`http://127.0.0.1:8000/videos/${videoId}/stream`);
    } else {
      setVideoUrl(null);
    }
  }, [videoId]);

  function handleVideoEnded() {
    if (videoRef.current) {
      videoRef.current.currentTime = 0;
      videoRef.current.pause();
    }
  }

  function handlePlayPause() {
    if (videoRef.current) {
      if (videoRef.current.paused) {
        videoRef.current.play();
      } else {
        videoRef.current.pause();
      }
    }
  }

  return (
    <div style={{ minHeight: "100vh", backgroundColor: "#1a1a1a", color: "white" }}>
      <nav style={{ 
        padding: "15px 20px", 
        borderBottom: "1px solid #333",
        display: "flex",
        justifyContent: "space-between",
        alignItems: "center",
        backgroundColor: "#0d0d0d"
      }}>
        <Link to="/" style={{ textDecoration: "none", color: "white" }}>
          <h2 style={{ margin: 0 }}>WatchCove</h2>
        </Link>
        <div style={{ display: "flex", gap: "10px" }}>
          <Link to="/" style={{ textDecoration: "none" }}>
            <button style={{ 
              padding: "8px 16px", 
              backgroundColor: "#333", 
              color: "white", 
              border: "1px solid #444",
              borderRadius: "4px",
              cursor: "pointer"
            }}>
              Home
            </button>
          </Link>
          <Link to="/upload" style={{ textDecoration: "none" }}>
            <button style={{ 
              padding: "8px 16px", 
              backgroundColor: "#333", 
              color: "white", 
              border: "1px solid #444",
              borderRadius: "4px",
              cursor: "pointer"
            }}>
              Upload
            </button>
          </Link>
          <Link to="/library" style={{ textDecoration: "none" }}>
            <button style={{ 
              padding: "8px 16px", 
              backgroundColor: "#333", 
              color: "white", 
              border: "1px solid #444",
              borderRadius: "4px",
              cursor: "pointer"
            }}>
              Library
            </button>
          </Link>
        </div>
      </nav>

      <main style={{ 
        display: "flex", 
        flexDirection: "column", 
        alignItems: "center", 
        justifyContent: "center",
        minHeight: "calc(100vh - 80px)",
        padding: "20px"
      }}>
        <div style={{ 
          width: "100%", 
          maxWidth: "900px",
          aspectRatio: "16/9",
          backgroundColor: "#000",
          borderRadius: "8px",
          overflow: "hidden",
          position: "relative",
          boxShadow: "0 4px 20px rgba(0,0,0,0.5)"
        }}>
          {videoUrl ? (
            <>
              {error && (
                <p role="alert" style={{ color: "#ff6b6b", padding: "10px" }}>
                  {error}
                </p>
              )}
              <video
                ref={videoRef}
                src={videoUrl}
                controls
                style={{ width: "100%", height: "100%" }}
                onLoadStart={() => setError(null)}
                onEnded={handleVideoEnded}
                onError={(e) => {
                  setError("Failed to load video. The video format may not be supported by your browser.");
                }}
              >
                Your browser does not support the video tag.
              </video>
            </>
          ) : (
            <div style={{
              width: "100%",
              height: "100%",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "center",
              backgroundColor: "#000"
            }}>
              {error ? (
                <div style={{ textAlign: "center", color: "#ff6b6b" }}>
                  <p style={{ fontSize: "18px", marginBottom: "10px" }}>Error loading video</p>
                  <p style={{ fontSize: "14px", color: "#888", marginBottom: "20px" }}>{error}</p>
                  <Link to="/library">
                    <button style={{
                      padding: "10px 20px",
                      backgroundColor: "#e50914",
                      color: "white",
                      border: "none",
                      borderRadius: "4px",
                      cursor: "pointer",
                      fontSize: "16px"
                    }}>
                      Go to Library
                    </button>
                  </Link>
                </div>
              ) : (
                <div style={{ textAlign: "center", color: "#888" }}>
                  <div style={{
                    width: "80px",
                    height: "80px",
                    borderRadius: "50%",
                    border: "3px solid #333",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    margin: "0 auto 20px",
                    cursor: "pointer",
                    transition: "border-color 0.3s, background-color 0.3s"
                  }}>
                    <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="#888" strokeWidth="2" style={{ marginLeft: "4px" }}>
                      <polygon points="5 3 19 12 5 21 5 3"></polygon>
                    </svg>
                  </div>
                  <p style={{ fontSize: "18px", marginBottom: "10px" }}>No video selected</p>
                  <p style={{ fontSize: "14px", color: "#666" }}>Select a video from the Library to start watching</p>
                  <Link to="/library" style={{ marginTop: "20px", display: "inline-block" }}>
                    <button style={{
                      padding: "10px 20px",
                      backgroundColor: "#333",
                      color: "white",
                      border: "1px solid #444",
                      borderRadius: "4px",
                      cursor: "pointer",
                      fontSize: "16px"
                    }}>
                      Browse Library
                    </button>
                  </Link>
                </div>
              )}
            </div>
          )}
        </div>

        {!videoId && (
          <div style={{ marginTop: "30px", textAlign: "center", color: "#666" }}>
            <p>Welcome to WatchCove Player</p>
            <p style={{ marginTop: "10px" }}>Go to the <Link to="/library" style={{ color: "#e50914", textDecoration: "none" }}>Library</Link> to select a video</p>
          </div>
        )}
      </main>
    </div>
  );
}

export default PlayerPage;